// Reads a card's small print and says which of the possible printings it fits best.
// Reading a number cold goes wrong often; choosing between the few numbers a card can have hardly ever does.

import { cut } from "./vision.js";

const WIDE = 63, HIGH = 88, DENSE = 12.3, TALL = 2.6;                     // a card in millimetres; strips: pixels per millimetre, height in millimetres
const LEGIBLE = 1.2;                                                      // the letters seen for sure (in steps of the net) that make a closer look worthwhile
const TILT = 0.011;                                                       // about half a degree, as a share of the card's height over its width

/** Where the number is printed, by kind of card (the "line" of a printing): height, left edge, right edge, how far up and down to look (mm). */
const PLACES = {
  1: { y: 0.9509, x0: 0.005, x1: 0.43, reach: 3.2 },                      // Magic since mid-2014: number above, set code below, bottom left
  2: { y: 0.9555, x0: 0.03, x1: 0.71, reach: 2.4 },                       // Magic 2003 to 2014
  3: { y: 0.9375, x0: 0.15, x1: 0.79, reach: 2.4 },                       // Magic 1998 to 2003 and old-style reprints
  4: { y: 0.957, x0: 0.005, x1: 0.71, reach: 2.4 },                       // Flesh and Blood
};

/** The strip as the net wants it: middle at 0, spread 1. */
function levelled(d) {
  let mean = 0, s = 0;
  for (const v of d) mean += v;
  mean /= d.length;
  for (const v of d) s += (v - mean) * (v - mean);
  s = Math.sqrt(s / d.length) + 4;
  for (let i = 0; i < d.length; i++) d[i] = (d[i] - mean) / s;
  return d;
}

/** The quad turned a little: the left side goes up and the right side down by half of `tilt` card heights. */
function turned(q, tilt) {
  if (!tilt) return q;
  const dx = (q[3][0] - q[0][0] + q[2][0] - q[1][0]) / 2, dy = (q[3][1] - q[0][1] + q[2][1] - q[1][1]) / 2;
  return q.map(([x, y], i) => { const s = i === 0 || i === 3 ? -0.5 : 0.5; return [x + s * tilt * dx, y + s * tilt * dy]; });
}

export class Reader {
  constructor(nets) {
    this.nets = nets;
    this.letters = new Map([...nets.head.nets.reader.chars].map((c, i) => [c, i + 1]));                 // 0 is "no letter here"
  }

  /** What the net sees in one strip: for every step along it, how much less likely each letter is than the likeliest one. */
  look(pics, q, place, off, tilt) {
    const w = Math.round((place.x1 - place.x0) * WIDE * DENSE / 4) * 4, y = place.y + off / HIGH, half = TALL / 2 / HIGH;
    const o = this.nets.run("reader", { c: 1, h: 32, w, d: levelled(cut(pics, turned(q, tilt), w, 32, [place.x0, y - half, place.x1, y + half], true)) });
    const T = o.w, C = o.c, d = new Float32Array(T * C);
    let sure = 0;
    for (let t = 0; t < T; t++) {
      let top = -Infinity, at = 0, all = 0;
      for (let c = 0; c < C; c++) { const v = o.d[c * T + t]; if (v > top) { top = v; at = c; } }
      for (let c = 0; c < C; c++) { const v = o.d[c * T + t] - top; d[t * C + c] = v; all += Math.exp(v); }
      if (at) sure += 1 / all - 0.5;
    }
    return { T, C, d, off, tilt, sure };
  }

  /** Strips above, on and below the expected height, then a closer look around the two surest. The edge found is often the sleeve's, not the card's. */
  strips(pics, q, kind) {
    const place = PLACES[kind], out = [], n = Math.round(place.reach / 0.9);
    for (let i = -n; i <= n; i++) out.push(this.look(pics, q, place, i * 0.9, 0));
    for (const s of out.filter((s) => s.sure > LEGIBLE).sort((a, b) => b.sure - a.sure).slice(0, 2)) {
      for (const tilt of [-TILT, TILT]) out.push(this.look(pics, q, place, s.off, tilt));
      for (const by of [-0.45, 0.45]) out.push(this.look(pics, q, place, s.off + by, 0));
    }
    return out;
  }

  /** How well a text fits a strip, wherever on it: 0 if it was read letter for letter, less for every letter that had to be bent. */
  fit({ T, C, d }, text) {
    const ids = [], n = text.length, inside = new Float64Array(n).fill(-1e9), after = new Float64Array(n).fill(-1e9);
    for (const c of text) ids.push(this.letters.get(c) ?? 0);
    let best = -1e9;
    for (let t = 0; t < T; t++) {
      const e = t * C;
      for (let i = n - 1; i >= 0; i--) {                                  // from the last letter, so that inside[i - 1] is still the step before
        let v = i ? Math.max(inside[i], after[i - 1], ids[i] !== ids[i - 1] ? inside[i - 1] : -1e9) : Math.max(inside[0], 0);
        after[i] = Math.max(inside[i], after[i]) + d[e];
        inside[i] = v + d[e + ids[i]];
      }
      if (inside[n - 1] > best) best = inside[n - 1];
    }
    return best;
  }

  /** The best fit of any of the texts on any of the strips; a longer text that fits says more than a short one. */
  best(strips, texts) {
    let top = -1e9;
    for (const x of texts) for (const s of strips) top = Math.max(top, this.fit(s, x) + 0.4 * x.length);
    return top;
  }

  /** The texts of a strip read letter by letter, for tests and for "what did it see". */
  spell({ T, C, d }) {
    const chars = this.nets.head.nets.reader.chars;
    let out = "", last = 0;
    for (let t = 0; t < T; t++) { let at = 0; for (let c = 0; c < C; c++) if (d[t * C + c] === 0) { at = c; break; } if (at && at !== last) out += chars[at - 1]; last = at; }
    return out;
  }

  /**
   * How well each printing fits the small print. Returns {score, foil} per printing: foil above 0 leans to the star that
   * marks a foil card, below 0 to the dot of a plain one. A printing without a number gets no score.
   */
  compare(pics, q, cat, printings) {
    const seen = new Map(), known = new Map(), out = new Map();
    const strips = (kind) => { if (!seen.has(kind)) seen.set(kind, this.strips(pics, q, kind)); return seen.get(kind); };
    const once = (kind, texts) => { const k = kind + texts.join("\n"); if (!known.has(k)) known.set(k, this.best(strips(kind), texts)); return known.get(k); };
    for (const p of printings) {
      const kind = cat.line[p];
      if (!PLACES[kind]) { out.set(p, null); continue; }
      const t = texts(cat, p), star = t.code && once(kind, t.code.map((c) => c + "★")), dot = t.code && once(kind, t.code.map((c) => c + "•"));
      out.set(p, { score: once(kind, t.number) + (t.mark ? once(kind, t.mark) : 0) + (t.code ? Math.max(star, dot) : 0), foil: t.code ? star - dot : 0 });
    }
    return out;
  }
}

/** Every way a printing's number can be written on the card. */
function texts(cat, p) {
  const full = cat.numbers[p].toUpperCase(), n = full.replace(/\D+$/, "").replace(/^.*\D/, ""), k = +n, R = cat.rarityLetter(p), kind = cat.line[p];
  if (kind === 4) {
    const edition = cat.head.editions[cat.edition[p]], set = full.slice(0, 3), ring = edition === "unlimited" && set !== "WTR" && set !== "ARC" ? "○" : "●";
    if (set === "WTR" || set === "ARC") return edition === "unlimited" ? { number: [full], mark: [`●${R} ${full}`, `● ${full}`, `○${R} ${full}`, `○ ${full}`] } : { number: [full], mark: [`${full}-${R}`] };
    return edition === "first" || edition === "unlimited" ? { number: [full], mark: [`${ring}${R} ${full}`, `${ring} ${full}`] } : { number: [full] };
  }
  if (kind === 1) { const code = cat.head.codes[cat.code[p]].toUpperCase(); return { number: [String(k).padStart(3, "0") + "/", `${R} ${String(k).padStart(4, "0")}`, `${String(k).padStart(3, "0")} ${R}`, String(k).padStart(3, "0")], code: [`${code} `, code] }; }
  const total = cat.total[p];
  return { number: total === 1 ? [` ${k}`] : [total ? ` ${k}/${total}` : ` ${k}/`] };
}
