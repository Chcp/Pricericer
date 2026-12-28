// What a batch of scanned cards is worth and what still needs an answer. No page code in here, so it can be tested alone.
//
// A card: {id, kind: "card", photo, order, q, row, column, options: [printing], pick, finish, condition, qty, done, said, picture}
// where a printing is what Catalogue.describe() returns, `pick` is the option chosen (-1: none) and `done` says that the
// person has answered or corrected it. `said` is what the scanner said; an answer does not change it.

const DOUBT = 0.5;                                                        // a lowest price under this share of the next one may be a wrong match
const GAP = 500;                                                          // cents: from here another finish or a look-alike is worth a mention
const LEVEL = 1.5;                                                        // printings this close in the scanner's score look the same to it
const AGAIN = 0.7;                                                        // a page with this share of its cards on an earlier photo is that page again
const NOTHING = { low: 0, next: 0, bid: 0, stores: 0 };
export const STAR = 1;                                                   // how surely the foil star must be read to set the finish by itself

export const CONDITIONS = { NM: "Near mint", LP: "Lightly played", MP: "Moderately played", HP: "Heavily played", DMG: "Damaged" };

const PLAIN = ["nonfoil", "standard"];

export const chosen = (card) => card.options[card.pick];

/** What two photos of a card agree on, even if its printing is still a question: its name, and its colour if it comes in several. */
export const seen = (card) => { const { name, colour } = chosen(card); return `${name} ${colour ?? ""}`; };

/** What is written down about a printing that the scanner suggested. */
export const identity = ({ game, name, set, number, edition, variant, score }) => ({ game, name, set, number, edition, variant, score });

/** Whether a card's options are different cards, not just printings of one. */
export const severalNames = ({ options }) => options.some((o) => o.name !== options[0].name);

/** The finish to start from: the one asked for if the printing has it, else the closest ("plain" or "foil"), else its first. */
export function finishOf(printing, want) {
  const { finishes } = printing, plain = want === "plain" || PLAIN.includes(want);
  return finishes.includes(want) ? want : finishes.find((f) => PLAIN.includes(f) === plain) ?? finishes[0];
}
export const price = (card) => chosen(card)?.prices[card.finish] ?? NOTHING;
export const doubtful = ({ low, next }) => low > 0 && low < next * DOUBT;
export const money = (cents) => `A$${(cents / 100).toLocaleString("en-AU", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;

/** Whether a printing is one of a few hundred numbered copies (123z) of a normal one. */
const numbered = (o) => /\dz$/.test(o.number);

/**
 * The printings that look the same down to the small print, such as a stamped promo or a reprint from The List, when they
 * sell for quite different prices. A numbered copy always does, and mostly no store has one to compare with.
 */
export function twins(card) {
  const c = chosen(card), same = card.options.filter((o) => o.print === c.print && Math.abs(o.score - c.score) < LEVEL), lows = same.map((o) => o.prices[finishOf(o, card.finish)].low).filter(Boolean);
  return same.length > 1 && same.some(numbered) || lows.length > 1 && Math.max(...lows) - Math.min(...lows) > GAP ? same : [];
}

const TELLS = [
  [(o) => o.set === "plst", "One from The List has a small symbol in its bottom left corner."],
  [(o) => /\d[ps]$/.test(o.number), "A promo has a date or a symbol stamped on its picture."],
  [numbered, "A numbered copy has a number such as 123/500 on its picture."],
];

/** "sure", "check" or "unknown", with the question to ask and the printings to choose from. */
export function status(card, { look }) {
  if (!chosen(card)) return { mark: "unknown", ask: card.options.length ? "Is it one of these?" : "Type its number or name" };
  if (card.done) return { mark: "sure" };
  if (card.said?.state === "check") return { mark: "check", ask: severalNames(card) ? "Which card is it?" : card.options.length > 1 ? "Which printing is it?" : "Is it this one?", from: card.options };
  const same = twins(card);
  if (same.length) return { mark: "check", ask: `Same number, another price. ${TELLS.filter(([is]) => same.some(is)).map(([, how]) => how).join(" ") || "Which one is it?"}`, from: same };
  if (look && price(card).low >= look * 100) return { mark: "check", ask: `Over A$${look}, so have a second look` };
  return { mark: "sure" };
}

/** What to offer for a card in cents: a share of its lowest sale price, to the nearest 5 cents. */
export const offer = (card, { share }) => Math.round(price(card).low * share / 500) * 5;

/** The other finishes whose price differs enough to matter: [[finish, cents]]. */
export function otherFinishes(card) {
  const c = chosen(card), { low } = price(card);
  return c ? c.finishes.filter((f) => f !== card.finish && c.prices[f].low && Math.abs(c.prices[f].low - low) > GAP).map((f) => [f, c.prices[f].low]) : [];
}

export function totals(cards, settings) {
  const t = { cards: 0, low: 0, offer: 0, open: 0, unpriced: 0 };
  for (const c of cards) {
    if (!chosen(c)) { t.open++; continue; }                               // a place without a name is not a card yet
    t.cards += c.qty;
    t.low += c.qty * price(c).low;
    t.offer += c.qty * offer(c, settings);
    if (status(c, settings).mark !== "sure") t.open++;
    else if (!price(c).low) t.unpriced++;
  }
  return t;
}

/** Cheap cards that fold away: everything settled under the chosen price (in dollars, 0 = never). */
export const folded = (card, settings) => settings.fold > 0 && price(card).low > 0 && price(card).low < settings.fold * 100 && status(card, settings).mark === "sure";

/** Questions that the same set and edition would also answer: [[card, option index]]. */
export function alsoAnswered(cards, card, settings) {
  const c = chosen(card), out = [];
  for (const other of cards) {
    if (other === card || other.done || other.said?.state !== "check" || status(other, settings).mark !== "check") continue;
    const i = other.options.findIndex((o) => o.game === c.game && o.set === c.set && o.edition === c.edition);
    if (i >= 0 && !other.options.some((o) => numbered(o) && o.print === other.options[i].print)) out.push([other, i]);      // whether it is a numbered copy only the card can tell
  }
  return out;
}

/** The earlier photo that shows the same cards, if there is one: {photo, same}. Glare may have hidden most names on it, but not the places of the cards. */
export function seenBefore(fresh, cards) {
  const names = (list) => list.filter(chosen).map(seen), mine = names(fresh);
  if (mine.length < 3) return null;                                       // two copies of one card are nothing unusual
  const photos = new Map();
  for (const c of cards) photos.set(c.photo, [...(photos.get(c.photo) ?? []), c]);
  for (const [photo, list] of photos) {
    const theirs = names(list), left = [...theirs], same = mine.filter((n) => { const i = left.indexOf(n); if (i < 0) return false; left.splice(i, 1); return true; }).length;
    if (same >= AGAIN * mine.length || same > 2 && same >= AGAIN * theirs.length && list.length >= AGAIN * fresh.length) return { photo, same };
  }
  return null;
}

/** A card as Pricer takes it: its identity, never just its text. */
export const line = (card, settings, place = "") => {
  const { game, name, set, number, edition, variant } = chosen(card);
  return { qty: card.qty, game, name, set, number, finish: card.finish, edition, variant, condition: card.condition, place, offer: settings.mode === "buy" ? offer(card, settings) / 100 : null };
};

/** The table that Card list reads, for when the phone is not connected to Pricer. */
export function table(lines) {
  const heads = ["Qty", "Game", "Name", "Set", "Number", "Finish", "Edition", "Variant", "Condition", "Place", "Offer"];
  const cell = (v) => { const s = String(v ?? "").replace(/^(?=[=+\-@])/, "'"); return /[",\n]/.test(s) ? `"${s.replaceAll('"', '""')}"` : s; };   // or a sheet would run "+2 Mace"
  return [heads, ...lines.map((l) => heads.map((h) => l[h.toLowerCase()]))].map((r) => r.map(cell).join(",")).join("\r\n") + "\r\n";
}

/** What the scanner said against what the person made of it. Only cards that were looked at count as proof. */
export function report(cards) {
  const same = (a, b) => a.game === b.game && a.set === b.set && a.number === b.number && a.name === b.name && a.edition === b.edition;
  const rows = cards.filter((c) => c.said).map((c) => {
    const now = chosen(c), said = c.said.options[0], asked = c.said.state === "sure" && twins(c).length;
    return { said: asked ? { ...c.said, state: "check" } : c.said, now: now && { game: now.game, name: now.name, set: now.set, number: now.number, edition: now.edition, finish: c.finish },
             right: Boolean(now && said && c.said.state !== "unknown" && same(now, said)), looked: c.done };
  });
  const of = (state) => rows.filter((r) => r.said.state === state), right = (list) => list.filter((r) => r.right).length;
  return { cards: rows.length, sure: of("sure").length, sureRight: right(of("sure")), check: of("check").length, checkRight: right(of("check")), unknown: of("unknown").length, rows };
}
