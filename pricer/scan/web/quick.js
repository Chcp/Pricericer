// Quick entry: "WTR043", "mh3 123f x2", then just "124" for the next card of that set. pricer/scan/quick.py reads the same
// things in the desktop app; tests/quick_cases.json holds both to the same answers.

const FINISH = { f: "foil", foil: "foil", r: "foil", rf: "foil", rainbow: "foil", c: "cold", cf: "cold", cold: "cold", e: "etched", etched: "etched" };

/** {game, set, number, finish, qty} or, for anything that is not a number, {name, finish, qty}. known(game, set) says whether a set exists. */
export function parse(text, known, last = null) {
  const out = { qty: 1, finish: "plain" }, words = [];
  for (const w of text.trim().split(/\s+/).filter(Boolean)) {
    const times = /^(?:x(\d{1,3})|(\d{1,3})x)$/i.exec(w);
    if (times) out.qty = +(times[1] ?? times[2]); else words.push(w);
  }
  if (words.length > 1 && FINISH[words.at(-1).toLowerCase()]) out.finish = FINISH[words.pop().toLowerCase()];
  const [first = "", second, ...rest] = words, number = /^((?:[a-z0-9]{2,5}-)?[a-z]*\d+[a-z]?|\d+[★*])$/i;
  /** "123f" is card 123 in foil, unless a letter belongs to the number ("123a"). */
  const at = (game, set, n) => {
    const foil = /^(\d+)([frce])$/i.exec(n);
    if (foil) { out.finish = FINISH[foil[2].toLowerCase()]; n = foil[1]; }
    return { ...out, game, set: set.toLowerCase(), number: n.replace("*", "★") };
  };
  const fab = /^(?:u-)?([a-z0-9]{3})(\d{3})$/i.exec(first);
  if (fab && !second && known("fab", fab[1])) return { ...out, game: "fab", set: fab[1].toLowerCase(), number: first.toUpperCase() };
  if (second && !rest.length && number.test(second) && known("mtg", first)) return at("mtg", first, second);
  if (!second && last && /^\d+[a-z★*]?$/i.test(first)) return last.game === "fab" ? { ...at("fab", last.set, first), number: last.set.toUpperCase() + first.replace(/\D+$/, "").padStart(3, "0") } : at("mtg", last.set, first);
  return { ...out, name: words.join(" ") };
}
