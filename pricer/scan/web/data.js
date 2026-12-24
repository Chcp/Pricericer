// Reads the three files the scanner works from (see pricer/scan/blob.py) and holds the card catalogue in memory.

const utf8 = new TextDecoder();
const TYPES = { i1: Int8Array, u1: Uint8Array, u2: Uint16Array, i4: Int32Array, u4: Uint32Array, f4: Float32Array };

/** A file as {head, get(name)}. The numbers are views into the file, not copies. */
export function open(buffer) {
  if (utf8.decode(new Uint8Array(buffer, 0, 4)) !== "PRC1") throw new Error("This is not a Pricer scan file.");
  const n = new DataView(buffer).getUint32(4, true), head = JSON.parse(utf8.decode(new Uint8Array(buffer, 8, n)));
  const get = (name) => {
    const [type, at, count] = head.arrays[name];
    return type === "text" ? utf8.decode(new Uint8Array(buffer, 8 + n + at, count)).split("\n") : new TYPES[type](buffer, 8 + n + at, count);
  };
  return { head, get };
}

export const FINISHES = ["nonfoil", "foil", "etched", "standard", "rainbow", "cold", "gold_cold"];
export const FINISH_NAMES = { nonfoil: "Non-foil", foil: "Foil", etched: "Etched foil", standard: "Non-foil", rainbow: "Rainbow foil", cold: "Cold foil", gold_cold: "Gold cold foil" };
const RARITY = " CURMSTFLPVB";                                            // the letter printed on the card; a blank is "unknown"

/** Card names compared without accents, case or punctuation, as pricer.util.norm_name does. */
export const plainName = (s) => s.normalize("NFKD").replace(/[\u0300-\u036f]/g, "").toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();

export class Catalogue {
  constructor(file) {
    const { head, get } = file;
    this.head = head;
    this.names = get("names");
    this.plain = this.names.map(plainName);
    this.numbers = get("number");
    for (const k of ["name", "set", "art", "line", "finishes", "edition", "variant", "rarity", "top", "total", "code", "low", "next", "bid", "stores"]) this[k] = get(k);
    this.fresh = get("fresh");                                            // fingerprints of cards newer than the fingerprint file
    const owned = get("owned");                                           // old printings carry no number, so they have a picture of their own as well
    this.owner = new Map([...get("owner")].map((p, i) => [owned[i], p]));
    this.own = new Map([...this.owner].map(([a, p]) => [p, a]));
    this.size = this.name.length;
    this.first = new Uint32Array(this.size + 1);                          // where a printing's prices start: one place per finish
    for (let p = 0, at = 0; p < this.size; p++) { this.first[p] = at; for (let f = this.finishes[p]; f; f &= f - 1) at++; this.first[p + 1] = at; }
    const arts = head.arts, count = this.artStart = new Uint32Array(arts + 1);
    for (const a of this.art) if (a >= 0) count[a + 1]++;
    for (let a = 0; a < arts; a++) count[a + 1] += count[a];
    const next = count.slice();
    this.artList = new Uint32Array(count[arts]);
    for (let p = 0; p < this.size; p++) if (this.art[p] >= 0) this.artList[next[this.art[p]]++] = p;
    this.bySet = new Map();
    head.sets.forEach((s, i) => this.bySet.set(`${s.game} ${s.code}`.toLowerCase(), i));
  }

  /** The printings that share a picture, or that look like the one printing it shows. */
  ofArt(a) {
    if (this.owner.has(a)) a = this.art[this.owner.get(a)];
    return this.artList.subarray(this.artStart[a], this.artStart[a + 1]);
  }

  /** The picture closest to a printing: its own, or the one it shares. */
  picture(p) { return this.own.get(p) ?? this.art[p]; }

  game(p) { return this.head.sets[this.set[p]].game; }

  rarityLetter(p) { return RARITY[this.rarity[p]] ?? " "; }

  finishesOf(p) { return FINISHES.filter((_, i) => this.finishes[p] >> i & 1); }

  /** Lowest, next-lowest and best buylist price in cents (0 = none) and the number of stores selling it. */
  price(p, finish) {
    let at = this.first[p];
    for (const f of this.finishesOf(p)) { if (f === finish) return { low: this.low[at], next: this.next[at], bid: this.bid[at], stores: this.stores[at] }; at++; }
    return { low: 0, next: 0, bid: 0, stores: 0 };
  }

  /** How many stores sell a printing, in the finish most of them sell. */
  sellers(p) { return Math.max(...this.stores.subarray(this.first[p], this.first[p + 1]), 0); }

  /** What the small print of a printing says. A stamped promo or a reprint from The List says the same as the original. */
  print(p) { return [this.head.codes[this.code[p]], this.numbers[p].replace(/[psz★†]+$/, "").replace(/^.*-/, ""), this.head.editions[this.edition[p]]].join(" "); }

  /** Everything the page shows about a printing. */
  describe(p) {
    const s = this.head.sets[this.set[p]], prices = {};
    for (const f of this.finishesOf(p)) prices[f] = this.price(p, f);
    return {
      p, game: s.game, name: this.names[this.name[p]], set: s.code, setName: s.name, year: s.year, number: this.numbers[p], print: this.print(p),
      colour: this.head.colours[this.top[p]], edition: this.head.editions[this.edition[p]], variant: this.head.variants[this.variant[p]], finishes: this.finishesOf(p), prices,
      label: [this.head.editionNames[this.edition[p]], this.head.variantNames[this.variant[p]]].filter(Boolean).join(", "),
    };
  }

  /** Printings of a set with this number, leading zeros aside. */
  at(game, set, number) {
    const want = number.toLowerCase().replace(/^0+(?=\d)/, ""), i = this.bySet.get(`${game} ${set}`.toLowerCase()), out = [];
    if (i === undefined) return out;
    const { start, end } = this.head.sets[i];
    for (let p = start; p < end; p++) if (this.numbers[p].toLowerCase().replace(/^0+(?=\d)/, "") === want) out.push(p);
    return out;
  }

  /** Names that hold every word typed, best first: names that start with the text, then shorter names. */
  search(text, limit = 12) {
    const want = plainName(text), words = want.split(" "), hits = [];
    if (want.length < 2) return [];
    for (let i = 0; i < this.plain.length; i++) if (words.every((w) => this.plain[i].includes(w))) hits.push(i);
    const rank = (i) => (this.plain[i].startsWith(want) ? 0 : 1000) + this.plain[i].length;
    return hits.sort((a, b) => rank(a) - rank(b)).slice(0, limit).map((i) => this.names[i]);
  }

  /** Every printing of a card, newest first. */
  printings(name) {
    const i = this.names.indexOf(name), out = [];
    for (let p = 0; p < this.size; p++) if (this.name[p] === i) out.push(p);
    return out.sort((a, b) => this.head.sets[this.set[b]].year - this.head.sets[this.set[a]].year || a - b);
  }
}
