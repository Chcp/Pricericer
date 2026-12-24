// Draws the batch: the photo with its marks on the left (or on top), the cards with their prices beside it.

import { ask, batch, cardsOf, change, changePhotos, choose, counted, improve, joined, photoOf, remove, removePhotos, saveList, saveTest, startAgain, type } from "./app.js";
import { CONDITIONS, chosen, doubtful, folded, money, offer, otherFinishes, price, report, severalNames, status, totals } from "./batch.js";
import { FINISH_NAMES } from "./data.js";
import { $, choices, h, icon, say, stepper, svg } from "./dom.js";
import { learn } from "./learn.js";
import { saveSettings, settings } from "./store.js";

const JOBS = [["sell", "Selling"], ["buy", "Buying"], ["binder", "Binder"]];
const MARKS = { sure: ["tick", "Sure"], check: ["ask", "To check"], unknown: ["dash", "Not recognised"] };
const SHORT = { ...FINISH_NAMES, etched: "Etched", rainbow: "Rainbow", gold_cold: "Gold foil" };                // on a narrow chip
const LEAST = 0.4;                                                        // the least share of a photo's width and height to show
const STEP = 6;                                                           // groups to draw at once when the page opens
const SLOW = 2500;                                                        // milliseconds after which the wait for the card list is explained
const FEW = 4;                                                            // printings to offer straight in the list; more behind a button

let shown = null, camera = null, phone = false, opened = null, room = STEP, broken = false;
const pictures = new Map();                                               // a card's or photo's picture as an address
const drawn = new Map();                                                  // the groups on the page: {stamp, box}

const url = (row) => { if (!row.picture) return ""; if (!pictures.has(row.id)) pictures.set(row.id, URL.createObjectURL(row.picture)); return pictures.get(row.id); };
/** Frees the pictures of cards and photos that are gone. If they come back they get a new address. */
export const forget = (gone) => { for (const { id } of gone) { URL.revokeObjectURL(pictures.get(id)); pictures.delete(id); } };
const small = (s) => s.split(", ").map((w) => (/^(Japanese|Phyrexian)$/.test(w) ? w : w.charAt(0).toLowerCase() + w.slice(1))).join(", ");
/** A dot in the colour of a Flesh and Blood card's pitch; the words beside it say the colour too. */
const pip = (o) => (o.colour ? h(`i.pip.${o.colour}`) : null);
const mark = (card) => MARKS[status(card, settings).mark];

// ---- words ----

/** "WTR069, blue, unlimited" or "Secret Lair Drop 97". */
export const printingText = (o) => [o.game === "fab" ? o.number : `${o.setName} ${o.number}`, o.colour, o.label && small(o.label)].filter(Boolean).join(", ");
export const about = (card) => { const c = chosen(card); return `${printingText(c)}${c.finishes.length === 1 || /^(nonfoil|standard)$/.test(card.finish) ? "" : `, ${small(FINISH_NAMES[card.finish])}`}`; };
export const setAnd = (o) => [o.setName, o.game === "fab" && o.edition !== "none" && o.label ? small(o.label) : ""].filter(Boolean).join(", ");
export const titleOf = (photo, ...more) => (more.length ? "Single cards" : photo.name || `Photo ${batch.photos.indexOf(photo) + 1 || batch.photos.length + 1}`);
export const placeOf = (card) => { const p = photoOf(card); return p && settings.mode === "binder" ? `${titleOf(p)}, row ${card.row}, pocket ${card.column}` : ""; };

// ---- the photo ----

export function show(photo) {
  if (camera?.on) return;
  shown = photo;
  drawStage();
}

function drawStage() {
  if (camera?.on) return;
  if (!shown) { $("stage").replaceChildren(empty()); return; }
  const cards = cardsOf(shown).filter((c) => c.q);
  $("stage").replaceChildren(h("div.photo", {}, picture(shown, cards.map(outline), cards)));
}

/** The photo with its marks, turned so that most cards stand upright, and only the part with the cards on it. */
function picture(photo, marks, cards = []) {
  const { w, h: high, turn = 0 } = photo, spot = ([x, y]) => [[x, y], [high - y, x], [w - x, high - y], [y, w - x]][turn], [wide, tall] = turn % 2 ? [high, w] : [w, high];
  const at = cards.flatMap((c) => c.q.map(([x, y]) => spot([x * w, y * high]))), edge = (i, full) => {
    if (!at.length) return [0, full];
    const v = at.map((p) => p[i]), pad = Math.max(0.03 * full, (LEAST * full - Math.max(...v) + Math.min(...v)) / 2), from = Math.max(0, Math.min(...v) - pad);
    return [from, Math.min(full, Math.max(...v) + pad) - from];
  }, [x, across] = edge(0, wide), [y, down] = edge(1, tall);
  return svg("svg", { viewBox: `${x} ${y} ${across} ${down}`, role: "group", "aria-label": titleOf(photo) },
    svg("g", { transform: ["", `translate(${high} 0) rotate(90)`, `translate(${w} ${high}) rotate(180)`, `translate(0 ${w}) rotate(-90)`][turn] }, svg("image", { href: url(photo), width: w, height: high }), ...marks));
}

/** A card's outline with its mark. Sure, to check and unknown differ in line and shape as well as in colour. */
function outline(card) {
  const { w, h: high } = shown, q = card.q.map(([x, y]) => [x * w, y * high]), wide = Math.hypot(q[1][0] - q[0][0], q[1][1] - q[0][1]), s = status(card, settings).mark, r = Math.max(wide * 0.3, w / 40);
  const mid = [(q[0][0] + q[2][0]) / 2, (q[0][1] + q[2][1]) / 2], open = () => { openCard(card); };
  return svg("g", { class: `card ${s}`, id: `on-${card.id}`, tabindex: 0, role: "button", "aria-label": `${mark(card)[1]}: ${chosen(card)?.name ?? "not recognised"}`, onclick: open, onkeydown: (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); open(); } } },
    svg("polygon", { points: q.map((p) => p.join(",")).join(" ") }), svg("use", { href: `#${mark(card)[0]}`, class: "badge", x: mid[0] - r / 2, y: mid[1] - r / 2, width: r, height: r, transform: `rotate(${-90 * (shown.turn ?? 0)} ${mid[0]} ${mid[1]})` }));
}

/** The photo at once, its outlines as they are found, and their marks as they are read. */
export function reading(photo, left) {
  if (camera?.on) return;
  shown = photo;
  $("stage").replaceChildren(h("div.photo.reading", {}, picture(photo, [])), h("p.under", {}, left ? `Reading. ${left} more to go.` : "Reading"));
  say("Reading the photo");
}
export function found(step, value) {
  const box = $("stage").querySelector(".reading svg");
  if (!box) return;
  const points = (q) => q.map(([x, y]) => `${x * shown.w},${y * shown.h}`).join(" ");
  if (step === "places") box.append(...value.map((q) => svg("polygon", { class: "seen", points: points(q) })));
  else box.append(svg("g", { class: `card ${value.state}` }, svg("polygon", { points: points(value.q) })));
}

function empty() {
  const way = phone ? "Photograph a binder page, cards on a table or a single card." : "Drop photos here, paste one, or choose them. Binder pages, cards on a table or single cards all work.";
  return h("div.empty", {}, svg("svg", { viewBox: "0 0 120 84", class: "page", "aria-hidden": "true" }, ...[...Array(8)].map((_, i) => svg("rect", { x: 8 + (i % 4) * 27, y: 6 + Math.floor(i / 4) * 38, width: 23, height: 32, rx: 2.5, class: i === 5 ? "one" : "" }))),
    h("p", {}, way), h("p.soft", {}, "Lay them flat, fill the frame and keep glare off the bottom left corner, where the number is."));
}

// ---- the list ----

const finder = (label, hint, pick) => {
  let last = null, hits = [], at = 0, turn = 0;
  const box = h("input", { type: "search", placeholder: hint, "aria-label": label, autocomplete: "off", spellcheck: false, enterKeyHint: "done" }), out = h("div.hits", { hidden: true });
  const take = (hit) => {
    if (typeof hit === "string") { box.value = hit; look(); return; }
    last = { game: hit.game, set: hit.set };
    pick(hit, entry.finish, entry.qty);
    box.value = "";
    out.hidden = true;
  };
  let entry = { finish: "plain", qty: 1 };
  const draw = () => {
    out.hidden = !hits.length && box.value.trim().length < 2;
    out.replaceChildren(...(hits.length ? hits.map((o, i) => h("button", { type: "button", className: i === at ? "on" : "", onclick: () => take(o) }, typeof o === "string" ? o : [h("span", {}, pip(o), h("b", {}, o.name), ` ${printingText(o)}`), h("small", {}, priceRange(o))])) : [h("p.soft", {}, "No card like that. A set and number work best: WTR043, or MH3 123.")]));
  };
  const look = async () => {
    const mine = ++turn, text = box.value;
    if (text.trim().length < 2 && !last) { hits = []; draw(); return; }
    const e = await ask("entry", { text, last });
    if (mine !== turn) return;
    entry = e;
    hits = [...e.printings.slice(0, 40), ...(e.printings.length ? [] : e.names)];
    at = 0;
    draw();
  };
  box.addEventListener("input", look);
  box.addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); at = Math.max(0, Math.min(hits.length - 1, at + (e.key === "ArrowDown" ? 1 : -1))); draw(); out.children[at]?.scrollIntoView({ block: "nearest" }); }
    if (e.key === "Enter") { e.preventDefault(); if (hits[at]) take(hits[at]); }
    if (e.key === "Escape") { box.value = ""; hits = []; out.hidden = true; }
    e.stopPropagation();
  });
  return h("div.finder", {}, box, out);
};

const priceRange = (o) => { const all = o.finishes.map((f) => o.prices[f].low).filter(Boolean); return all.length ? money(Math.min(...all)) + (Math.max(...all) > Math.min(...all) ? ` to ${money(Math.max(...all))}` : "") : "No price"; };

export function draw() {
  drawList();
  drawStage();
  drawTotals();
}

function drawList() {
  const groups = [], typed = batch.cards.filter((c) => !c.photo), of = new Map();
  for (const c of batch.cards) of.get(c.photo)?.push(c) ?? of.set(c.photo, [c]);
  for (const photo of [...batch.photos].reverse()) {                      // one card per photo, as from a webcam, needs no heading each
    const cards = of.get(photo.id) ?? [], alone = cards.length === 1 && chosen(cards[0]) && !photo.held && settings.mode !== "binder";
    if (alone && groups.at(-1)?.alone) { groups.at(-1).photos.push(photo); groups.at(-1).cards.push(...cards); } else groups.push({ alone, photos: [photo], cards });
  }
  if (typed.length) groups.push({ photos: [], cards: typed });
  place(groups.slice(0, room));
  if (groups.length > room) { room += STEP; setTimeout(drawList); }       // a long batch from last time comes in steps, the newest first
}

/** Puts the groups on the page. One in which nothing changed stays as it is, so a long batch is as quick as a short one. */
function place(groups) {
  const list = $("list"), now = new Map();
  let focus = null;
  for (const g of groups) {
    const key = g.photos.at(-1)?.id ?? "typed", old = drawn.get(key), parts = (box) => [...box.querySelectorAll("button, input, summary, .row")];
    const stamp = JSON.stringify([settings, g.photos.map((p) => [titleOf(p), p.held && [p.held, joined(p).better], p.finish, p.condition, p.copies]), g.cards.map((c) => [c.id, c.pick, c.options.length, c.finish, c.condition, c.qty, c.done, c.made, c.id === opened])]);
    const box = old?.stamp === stamp ? old.box : g.photos.length ? group(g) : typedIn(g);
    if (old && box !== old.box && old.box.contains(document.activeElement)) { const at = parts(old.box).indexOf(document.activeElement); focus = () => parts(box)[at]?.focus({ preventScroll: true }); }
    now.set(key, { stamp, box });
  }
  const boxes = [...now.values()].map((g) => g.box);
  for (const box of [...list.children]) if (!boxes.includes(box)) box.remove();
  let at = list.firstElementChild;
  for (const box of boxes) if (box === at) at = at.nextElementSibling; else list.insertBefore(box, at);
  drawn.clear();
  for (const [key, g] of now) drawn.set(key, g);
  focus?.();
}

const typedIn = ({ cards }) => h("section.group", { "aria-label": "Typed in" }, h("div.head", {}, h("h2", {}, "Typed in"), h("span.sum", {}, sum(cards))), rows(cards));

const sum = (cards) => { const t = totals(cards, settings); return `${t.cards} ${t.cards === 1 ? "card" : "cards"}, ${money(settings.mode === "buy" ? t.offer : t.low)}`; };

/** Everything from one photo, or from a run of photos with a card each: its settings, the places without a name, then the cards. */
function group({ photos, cards }) {
  const [photo] = photos, title = titleOf(...photos), all = (what) => changePhotos(photos, what);
  if (photo.held) {
    const { earlier, better } = joined(photo), first = earlier ? titleOf(earlier) : "an earlier photo";
    return h("section.group.held", { "aria-label": title }, h("div.head", {}, thumb(photo), h("h2", {}, title)),
      h("p", {}, `This looks like ${first} again: ${photo.held.same} of its ${cards.length} cards are the same.${better ? ` It can improve ${better === 1 ? "one card" : `${better} cards`} there.` : ""}`),
      h("div.acts", {}, better ? h("button.main", { onclick: () => improve(photo) }, `Improve ${first}`) : null, h("button", { onclick: () => removePhotos(photos) }, "Leave it out"), h("button", { onclick: () => all({ held: null }) }, "Add it anyway")));
  }
  const known = cards.filter(chosen), lost = cards.filter((c) => !chosen(c)), plain = known.length ? photo.finish === "plain" ? "plain" : "foil" : "";
  return h("section.group", { "aria-label": title },
    h("details.head", { open: photo.open, ontoggle: (e) => { photo.open = e.currentTarget.open; } },
      h("summary", { onclick: () => show(photo) }, thumb(photo), h("h2", {}, title), h("span.sum", {}, sum(cards)), icon("open")),
      h("div.whole", {},
        settings.mode === "binder" ? h("label", {}, "Name of this page", h("input", { value: photo.name, placeholder: title, onchange: (e) => all({ name: e.target.value.trim() }) })) : null,
        h("div", {}, h("span.label", {}, "Finish of all"), choices(`Finish of all cards, ${title}`, [["plain", "Non-foil"], ["foil", "Foil"]], plain, (finish) => all({ finish }))),
        h("div", {}, h("span.label", {}, "Condition of all"), choices(`Condition of all cards, ${title}`, Object.entries(CONDITIONS).map(([k]) => [k, k]), photo.condition, (condition) => all({ condition }))),
        h("div", {}, h("span.label", {}, photos.length > 1 ? "Copies of each" : "Copies in each pocket"), stepper("Copies of each card", photo.copies, (copies) => all({ copies }))),
        h("div.acts", {}, photos.length > 1 ? null : h("button", { onclick: () => { show(photo); $("stage").scrollIntoView({ block: "nearest" }); } }, "Show this photo"),
          h("button", { onclick: () => removePhotos(photos) }, photos.length > 1 ? `Remove these ${photos.length} cards` : "Remove this photo")))),
    lost.length ? h("div.lost", {}, h("p", {}, lost.length === 1 ? "One place without a name. Tap it to say what it is." : `${lost.length} places without a name. Tap one to say what it is.`),
      h("div.tiles", {}, lost.map((c) => h("button", { id: `tile-${c.id}`, "aria-label": `Not recognised, row ${c.row}, pocket ${c.column}`, onclick: () => openCard(c) }, h("img", { src: url(c), alt: "", width: 60, height: 84 }), icon("dash")))),
      h("button.quiet", { onclick: () => remove(lost) }, lost.length === 1 ? "Leave it out" : "Leave them all out"), lost.filter((c) => opened === c.id).map(row)) : null,
    rows(known));
}

const thumb = (photo) => h("span.thumb", {}, h(`img.turn${photo.turn ?? 0}`, { src: url(photo), alt: "" }));

/** The cards in reading order; cheap ones fold away under a line that says what they come to. */
function rows(cards) {
  const cheap = cards.filter((c) => folded(c, settings) && opened !== c.id), rest = cards.filter((c) => !cheap.includes(c));
  return h("ul.rows", {}, rest.map(row), cheap.length ? h("li.cheap", {}, h("details", {}, h("summary", {}, `${cheap.length} under ${money(settings.fold * 100)}, ${money(totals(cheap, settings).low)} together`, icon("open")), h("ul.rows", {}, cheap.map(row)))) : null);
}

function row(card) {
  const c = chosen(card), s = status(card, settings), state = s.mark, open = opened === card.id;
  const li = h(`li.row.${state}${open ? ".open" : ""}`, { id: `row-${card.id}`, tabIndex: -1, onkeydown: (e) => keys(e, card) });
  const turn = () => openCard(open ? null : card);
  if (c) li.append(
    h("button.face", { tabIndex: -1, "aria-hidden": "true", onclick: turn }, card.picture ? h("img", { src: url(card), alt: "", width: 60, height: 84 }) : h("span.blank"), icon(mark(card)[0])),
    h("button.what", { "aria-expanded": String(open), onclick: turn }, h("span.unseen", {}, `${mark(card)[1]}: `), h("span.name", {}, c.name), h("span.about", {}, pip(c), about(card)), settings.mode === "binder" && card.row ? h("span.about", {}, `Row ${card.row}, pocket ${card.column}`) : null),
    worth(card), chips(card));
  if (s.ask && c && !(open && s.from)) li.append(questionFor(card, s));   // open, its printings carry the question
  if (open) li.append(editor(card));
  return li;
}

/** The price that matters for the job, with what puts it in perspective. */
function worth(card) {
  const p = price(card), beside = [];
  if (settings.mode === "buy") beside.push(p.low ? `Sells from ${money(p.low)}` : "", p.bid ? `Stores pay ${money(p.bid)}` : "");
  else beside.push(p.next ? `Next ${money(p.next)}` : p.low ? "One store" : "");
  if (doubtful(p)) beside.push("Far below the rest");
  for (const [f, low] of otherFinishes(card).slice(0, 1)) beside.push(`${FINISH_NAMES[f]} ${money(low)}`);
  const big = settings.mode === "buy" ? offer(card, settings) : p.low;
  return h(`div.worth${doubtful(p) ? ".doubt" : ""}`, {}, big ? h("strong", {}, money(big)) : h("span.none", {}, "No price"), beside.filter(Boolean).map((t) => h("small", {}, t)));
}

/** Finish, condition and quantity, each one tap away. */
function chips(card) {
  const c = chosen(card), many = c.finishes.length > 1, order = Object.keys(CONDITIONS), next = (list, v) => list[(list.indexOf(v) + 1) % list.length];
  return h("div.chips", {},
    many ? h("button", { "aria-label": `${SHORT[card.finish]}. Change the finish`, onclick: () => change(card, { finish: next(c.finishes, card.finish) }) }, SHORT[card.finish]) : h("span.fixed", { title: FINISH_NAMES[card.finish] }, SHORT[card.finish]),
    h("button", { "aria-label": `${card.condition}, ${small(CONDITIONS[card.condition])}. Change the condition`, onclick: () => change(card, { condition: next(order, card.condition) }) }, card.condition),
    stepper(`How many ${c.name}`, card.qty, (qty) => change(card, { qty })));
}

/** One card's question, answered with one tap. */
function questionFor(card, { ask: question, from }) {
  const c = chosen(card), sureOf = !from, list = sureOf ? [c] : from.slice(0, FEW);
  if (!list.includes(c)) list.unshift(c);
  return h("div.question", {}, h("p", {}, question), h("div.answers", {}, list.map((o) => h("button", { className: o === c ? "first" : "", onclick: () => choose(card, o) }, h("span", {}, ...(sureOf ? ["It is right"] : [pip(o), severalNames(card) ? `${o.name}, ${printingText(o)}` : printingText(o)])), sureOf ? null : h("small", {}, priceRange(o)))),
    card.options.length > list.length || sureOf ? h("button.quiet", { onclick: () => openCard(card) }, sureOf ? "Change it" : "Others") : null));
}

/** Everything about one card: its picture beside the shop picture, all printings, and a box to say it is another card. */
function editor(card) {
  const c = chosen(card), named = !c || severalNames(card), list = h("div.printings", {}), fill = (options) => list.replaceChildren(...options.map((o) => h("button", { "aria-pressed": String(o === c), onclick: () => choose(card, o) }, shop(o), h("span", {}, pip(o), h("b", {}, named ? o.name : printingText(o)), named ? ` ${printingText(o)}` : null), h("small", {}, priceRange(o)))));
  fill(card.options.slice(0, 12));
  return h("div.editor", {},
    h("div.compare", {}, card.picture ? h("figure", {}, h("img", { src: url(card), alt: "Your photo of the card" }), h("figcaption", {}, "Yours")) : null, c ? h("figure", {}, shop(c), h("figcaption", {}, printingText(c))) : null),
    card.options.length > 1 || !c ? h("p", {}, status(card, settings).ask ?? "Printings that look like it") : null, card.options.length > 1 || !c ? list : null,
    c ? h("button.quiet", { onclick: async (e) => { e.currentTarget.remove(); fill(await ask("printings", { name: c.name })); if (!list.isConnected) document.querySelector(".editor .compare")?.after(list); } }, "Show every printing") : null,
    finder("Type its number or name", "Another card? Type its number or name", (o) => choose(card, o)),
    h("button.quiet", { onclick: () => remove([card]) }, c ? "Remove this card" : "Leave it out"));
}

/** The picture of a printing from its publisher or Scryfall, when there is a connection. */
const shop = (o) => h("img.shop", { src: `api/picture?${new URLSearchParams({ game: o.game, set: o.set, number: o.number, edition: o.edition, name: o.name })}`, alt: "", loading: "lazy", onerror: (e) => { e.target.classList.add("gone"); } });

// ---- moving about ----

export function openCard(card) {
  const before = opened;
  opened = card?.id ?? null;
  if (card && photoOf(card) && photoOf(card) !== shown) show(photoOf(card));
  for (const id of new Set([before, opened])) { const c = batch.cards.find((x) => x.id === id); if (c) { if (chosen(c)) drawCard(c); else draw(); } }
  if (card) focusOn(card);
}

function focusOn(card) {
  const li = $(`row-${card.id}`) ?? $(`tile-${card.id}`);
  if (!li) return;
  for (let e = li.parentElement; e; e = e.parentElement) if (e.tagName === "DETAILS") e.open = true;
  li.scrollIntoView({ block: li.offsetHeight > innerHeight / 2 ? "start" : "center", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
  li.focus({ preventScroll: true });
  document.querySelectorAll("#stage .now").forEach((e) => e.classList.remove("now"));
  $(`on-${card.id}`)?.classList.add("now");
}

/** The next card with a question, in the order of the list. */
export function nextQuestion(after = null) {
  const all = [...document.querySelectorAll("#list .row.check, #list .tiles button")].map((e) => batch.cards.find((c) => `row-${c.id}` === e.id || `tile-${c.id}` === e.id)).filter(Boolean);
  const next = all.find((c) => c !== after && (!after || c.photo === after.photo) && status(c, settings).mark === "check") ?? all.find((c) => c !== after && status(c, settings).mark === "check") ?? (after ? null : all[0]);
  if (next) focusOn(next); else if (after && opened === after.id) openCard(null);
}

/** Keys on a row, for the PC. */
function keys(e, card) {
  if (e.ctrlKey || e.metaKey || e.altKey || e.target.tagName === "INPUT" || !chosen(card)) return;
  const list = [...document.querySelectorAll("#list .row")], at = list.indexOf(e.currentTarget), c = chosen(card), go = (i) => { list[i]?.focus(); list[i]?.scrollIntoView({ block: "nearest" }); }, order = Object.keys(CONDITIONS), from = opened === card.id ? card.options : status(card, settings).from ?? card.options;
  const act = {
    ArrowDown: () => go(at + 1), ArrowUp: () => go(at - 1), n: () => nextQuestion(card), Delete: () => { remove([card]); },
    "+": () => change(card, { qty: card.qty + 1 }), "=": () => change(card, { qty: card.qty + 1 }), "-": () => change(card, { qty: Math.max(1, card.qty - 1) }),
    f: () => change(card, { finish: c.finishes[(c.finishes.indexOf(card.finish) + 1) % c.finishes.length] }), c: () => change(card, { condition: order[(order.indexOf(card.condition) + 1) % order.length] }),
  }[e.key] ?? (/^[1-9]$/.test(e.key) && from[e.key - 1] ? () => choose(card, from[e.key - 1]) : null);
  if (!act) return;
  e.preventDefault();
  act();
}

/** Draws one card again, in the list and on the photo, and keeps the focus where it was. */
export function drawCard(card) {
  const old = $(`row-${card.id}`), was = old?.contains(document.activeElement) ? [...old.querySelectorAll("button, input")].indexOf(document.activeElement) : -2;
  if (!old || !chosen(card) || old.closest(".lost")) { draw(); if (was > -2) $(`row-${card.id}`)?.focus({ preventScroll: true }); return; }
  const li = row(card);
  old.replaceWith(li);
  if (was === -1) li.focus({ preventScroll: true }); else if (was >= 0) (li.querySelectorAll("button, input")[was] ?? li).focus({ preventScroll: true });
  const on = $(`on-${card.id}`);
  if (on && shown) on.replaceWith(outline(card));
  const box = li.closest(".group"), head = box?.querySelector(".head .sum"), mine = (c) => box.contains($(`row-${c.id}`) ?? $(`tile-${c.id}`));
  if (head) head.textContent = sum(batch.cards.filter(mine));
}

// ---- top and bottom ----

export function drawTotals() {
  const cards = counted(), t = totals(cards, settings), buy = settings.mode === "buy", old = batch.info && (Date.now() - Date.parse(batch.info.prices)) / 864e5 > 14;
  const words = [`${t.cards} ${t.cards === 1 ? "card" : "cards"}${buy ? ` that sell from ${money(t.low)}` : ""}`, t.unpriced ? `${t.unpriced} without a price` : ""].filter(Boolean).join(", ");
  $("total").replaceChildren(h("strong", {}, money(buy ? t.offer : t.low)), h("span", {}, cards.length ? words : batch.info ? `Prices from ${date(batch.info.prices)}${old ? ", over two weeks old" : ""}` : broken ? "" : performance.now() < SLOW ? "Loading the card list" : "Getting the latest prices ready. This takes a few seconds after a price update."),
    t.open ? h("button.quiet", { onclick: () => nextQuestion() }, `${t.open} to check`) : "");
  $("send").hidden = !cards.some(chosen);
}
const date = (d) => (d ? new Date(d).toLocaleDateString("en-AU", { day: "numeric", month: "short" }) : "never");

export function loaded(info) {
  drawTotals();
  if (info.unseen && navigator.onLine) learn(info.unseen);
}

export function failed(message) {
  broken = true;
  drawTotals();
  $("stage").replaceChildren(h("div.empty", { role: "alert" }, h("p", {}, message), h("button", { onclick: () => location.reload() }, "Try again")));
}

function settingsBox() {
  const box = $("box"), number = (label, key, before, after) => h("label.field", {}, label, h("span", {}, before, h("input", { type: "number", min: 0, step: 1, inputMode: "numeric", value: settings[key], onchange: (e) => { saveSettings({ [key]: Math.max(0, +e.target.value || 0) }); draw(); } }), after));
  const flag = (label, key) => h("label.flag", {}, h("input", { type: "checkbox", checked: settings[key], onchange: (e) => saveSettings({ [key]: e.target.checked }) }), label), r = report(counted());
  box.replaceChildren(h("form", { method: "dialog" }, h("h2", { id: "box-title" }, "Settings"),
    number("Ask me to look twice at cards from", "look", "A$", ""), number("Fold away cards under", "fold", "A$", ""), number("When buying, offer this share of the lowest price", "share", "", "%"), flag("Sound", "sound"), flag("Vibration", "buzz"),
    h("h2", {}, "This batch"), h("div.acts", {}, h("button", { type: "button", onclick: saveList }, "Save as a file"), h("button", { type: "button", onclick: saveTest }, "Save test"), h("button", { type: "button", onclick: () => { box.close(); startAgain(); } }, "Start again")),
    r.cards ? h("p.soft", {}, `Of ${r.cards} cards scanned, ${r.sure} were called sure and ${r.sureRight} of those still stand. ${r.check} were asked about, ${r.unknown} had no name.`) : null,
    phone ? null : h("details", {}, h("summary", {}, "Keys"), h("dl", {}, [["Up, down", "go through the list"], ["1 to 9", "choose a printing"], ["F", "change the finish"], ["C", "change the condition"], ["+ and \u2212", "change the quantity"], ["N", "go to the next question"], ["Delete", "remove the card"], ["/", "type a card"]].flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, v)]))),
    h("button.main", {}, "Done")));
  box.showModal();
}

export function start(how) {
  ({ phone, camera } = how);
  $("quick").append(finder("Type a card", phone ? "Type a set and number, or a name" : "Type a card: WTR043, MH3 123 foil x2, or a name", type));
  $("settings").onclick = settingsBox;
  $("jobs").replaceWith(choices("What are you doing?", JOBS, settings.mode, (mode) => { saveSettings({ mode }); draw(); }));
  setTimeout(drawTotals, SLOW);
  show(batch.photos.at(-1) ?? null);
  draw();
  addEventListener("keydown", (e) => { if (e.key === "/" && !/INPUT|TEXTAREA/.test(e.target.tagName)) { e.preventDefault(); $("quick").querySelector("input").focus(); } });
}
