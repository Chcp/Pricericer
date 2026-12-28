// From a photo to a list of cards: find every card, line up its corners, name it by its picture, pick the printing by its
// small print, and say how sure that is. "The picture proposes, the printed number decides."

import { cut, fingerprint, fromUnit, levels, through } from "./vision.js";
import { Reader } from "./reader.js";

const CARD = 3;                                                           // outline score above which something is a card
const LEAD = 0.12, SAFE = 0.15, SURE = 0.2;                               // how far the best name must be ahead of the next: at all, without help from the small print, beyond any second look
const MAYBE = 0.1;                                                        // and to be asked about, where nothing else was found
const FADED = 0.25;                                                       // what the colours count in a second look: a foil's shine and a coloured lamp change them more than the lines
const ALIKE = 0.3;                                                        // pictures this close to the best one may be the card too
const PICTURE = 12;                                                       // what a point of picture likeness weighs against the small print
const PRINT = 1 / 3, CLEAR = 2 / 3;                                       // what a point of small print weighs once the name is known, and how far the best printing must be ahead of the next one
const READ = 1.5, READ_LEAD = 3;                                          // small print that names a card by itself: read letter for letter, and far ahead
const COMMON = 0.1;                                                       // what twice as many stores selling a printing is worth
const UNREAD = -6;                                                        // what a printing without a number scores where others have one
const TOP = 0.55, OUT = -4.5;                                             // what the look of the top weighs against the small print, and when it rules a printing out
const TELLING = new Set([1, 4]), LETTERS = 3;                             // the kinds of small print long enough for that, and the letters that must be seen to try
const LEGIBLE = 4 * 88;                                                   // pixels a card must be tall for its small print to be read at all

const REPRINT = 0.5, AGAIN = /-|[psz★†]$/;                               // The List, stamped promos, numbered copies and misprints repeat a card, number and all: take the original first
const COVERED = 0.3;                                                      // a nameless place that lies this much on named cards is not a card
const ODD = 1.2;                                                          // an outline this many times larger or smaller than those around it may hold two cards, or a part of one

const side = (a, b) => Math.hypot(b[0] - a[0], b[1] - a[1]);
const between = (a, b, t) => [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t];
const middle = (q) => [(q[0][0] + q[1][0] + q[2][0] + q[3][0]) / 4, (q[0][1] + q[1][1] + q[2][1] + q[3][1]) / 4];
const apart = (a, b) => side(middle(a), middle(b));
const slim = (q) => Math.min(side(q[0], q[1]), side(q[1], q[2]));
const size = (q) => Math.sqrt(side(q[0], q[1]) * side(q[1], q[2]));

/** Whether a point lies inside a card's corners. */
const inside = ([x, y], q) => q.every((a, i) => { const b = q[(i + 1) % 4], c = q[(i + 2) % 4]; return ((b[0] - a[0]) * (y - a[1]) - (b[1] - a[1]) * (x - a[0])) * ((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])) >= 0; });

/** Whether one of these outlines has quite another size than the four nearest to it. */
function odd(q, all) {
  const near = [...all].sort((a, b) => apart(a, q) - apart(b, q)).slice(1, 5).map(size).sort((a, b) => a - b), by = 2 * size(q) / (near[1] + near[2]);
  return near.length > 3 && Math.max(by, 1 / by) > ODD;
}

/** The share of a place that lies on some of the other ones. */
function covered(q, others) {
  const M = fromUnit(q);
  let n = 0;
  for (let i = 0; i < 35; i++) { const at = through(M, (i % 5 + 0.5) / 5, (Math.floor(i / 5) + 0.5) / 7); if (others.some((o) => inside(at, o))) n++; }
  return n / 35;
}

/** The nets were taught on blue, green, red from -1 to 1. */
function forNet(rgb) {
  const n = rgb.length / 3, d = new Float32Array(rgb.length);
  for (let c = 0; c < 3; c++) for (let i = 0, p = c * n, q = (2 - c) * n; i < n; i++) d[p + i] = rgb[q + i] / 127.5 - 1;
  return d;
}

/** Every colour measured against the white of the name bar, whatever the light. */
function whitened(rgb) {
  const n = rgb.length / 3, d = new Float32Array(rgb.length);
  for (let c = 0; c < rgb.length; c += n) {
    const white = rgb.slice(c, c + n).sort()[Math.floor(n * 0.85)] + 8;
    for (let i = c; i < c + n; i++) d[i] = rgb[i] / white * 2 - 1;
  }
  return d;
}

/** Whether the picture or the small print names the card. */
const known = (a) => a.sure > CARD && (a.read || a.ways[0]?.lead >= LEAD);

/** Drops every place that sits on a surer one. */
function apartOnly(places, share) {
  const out = [];
  for (const a of places.sort((x, y) => y.sure - x.sure)) if (out.every((b) => apart(a.q, b.q) > share * Math.min(slim(a.q), side(b.q[0], b.q[1])))) out.push(a);
  return out;
}

export class Scanner {
  constructor(nets, prints, catalogue) {
    this.nets = nets;
    this.prints = { mean: prints.get("mean"), project: prints.get("project") };
    this.scale = prints.head.scale;
    nets.hold([prints.get("prints"), catalogue.fresh], this.scale);
    this.cat = catalogue;
    this.reader = new Reader(nets);
  }

  /** Looks for cards in a square of the photo, seen n pixels wide. */
  look(pics, x0, y0, wide, n) {
    const { w, h } = pics[0], rgb = cut(pics, [[x0, y0], [x0 + wide, y0], [x0 + wide, y0 + wide], [x0, y0 + wide]], n, n), k = wide / n, N = n * n;
    for (let y = 0; y < n; y++) for (let x = 0; x < n; x++) if (x0 + (x + 0.5) * k > w || y0 + (y + 0.5) * k > h) { const i = y * n + x; rgb[i] = rgb[i + N] = rgb[i + 2 * N] = 0; }
    const o = this.nets.run("finder", { c: 3, h: n, w: n, d: forNet(rgb) }), M = o.w * o.h, out = [];
    for (let i = 0; i < M; i++) {
      const sure = 1 / (1 + Math.exp(-o.d[8 * M + i]));
      if (sure < 0.4) continue;
      const cx = (i % o.w + 0.5) * 16, cy = (Math.floor(i / o.w) + 0.5) * 16, q = [];
      for (let c = 0; c < 4; c++) q.push([x0 + (o.d[2 * c * M + i] * 64 + cx) * k, y0 + (o.d[(2 * c + 1) * M + i] * 64 + cy) * k]);
      out.push({ sure, q });
    }
    return apartOnly(out, 0.45);
  }

  /** Places that may hold a card, from the whole photo at two sizes. quick: at one. */
  find(pics, quick = false) {
    const big = Math.max(pics[0].w, pics[0].h), all = this.look(pics, 0, 0, big, 384);
    if (!quick) for (const a of this.look(pics, 0, 0, big, 192)) all.push({ sure: a.sure - 0.02, q: a.q });
    return all;
  }

  /** Places in overlapping parts of the photo, for cards too small to see in the whole. */
  findSmall(pics) {
    const { w, h } = pics[0], big = Math.max(w, h), part = Math.round(big * 0.6), e = part / 64, all = [];
    const starts = (n) => (n <= part ? [0] : n > part * 1.5 ? [0, (n - part) >> 1, n - part] : [0, n - part]);
    for (const x0 of starts(w)) for (const y0 of starts(h)) for (const { sure, q } of this.look(pics, x0, y0, part, 384)) {
      const xs = q.map((c) => c[0]), ys = q.map((c) => c[1]);             // a card cut off by the part's own edge is seen whole in another part
      if ((x0 === 0 || Math.min(...xs) > x0 - e) && (x0 + part >= w || Math.max(...xs) < x0 + part + e) && (y0 === 0 || Math.min(...ys) > y0 - e) && (y0 + part >= h || Math.max(...ys) < y0 + part + e)) all.push({ sure: sure + 0.1, q });
    }
    return all;
  }

  /** Guesses for one card that fills the photo: people hold it in the middle, a little turned at most. */
  middle(pics) {
    const { w, h } = pics[0], out = [];
    for (const share of [0.62, 0.78, 0.92]) for (const turn of [-0.35, -0.17, 0, 0.17, 0.35]) {
      const b = Math.min(h, w * 88 / 63) * share / 2, a = b * 63 / 88, c = Math.cos(turn), s = Math.sin(turn);
      out.push({ sure: 0, q: [[-a, -b], [a, -b], [a, b], [-a, b]].map(([x, y]) => [w / 2 + x * c - y * s, h / 2 + x * s + y * c]) });
    }
    return out;
  }

  /** Pulls the corners onto the card's own, in three looks that each start from the last. sure: how surely this is a card. */
  lineUp(pics, q) {
    let sure = 0;
    for (let pass = 0; pass < 3; pass++) {
      const o = this.nets.run("outline", { c: 3, h: 96, w: 64, d: forNet(cut(pics, q, 64, 96, [-0.2, -0.2, 1.2, 1.2])) }).d, M = fromUnit(q);
      q = [[0, 0], [1, 0], [1, 1], [0, 1]].map(([u, v], c) => through(M, u + o[2 * c] * 0.2, v + o[2 * c + 1] * 0.2));
      sure = o[8];
    }
    return { q, sure };
  }

  /** The pictures most like this one: [{art, like}], best first. */
  nearest(f, count = 24) {
    const { all, unit } = this.nets.likeness(f), top = [];
    let least = -Infinity;
    for (let a = 0; a < all.length; a++) {
      const s = all[a];
      if (s <= least) continue;
      let j = top.length < count ? top.length : count - 1;
      for (; j > 0 && top[j - 1].like < s; j--) top[j] = top[j - 1];
      top[j] = { art: a, like: s };
      if (top.length === count) least = top[count - 1].like;
    }
    return top.map(({ art, like }) => ({ art, like: like / unit }));
  }

  /** What the picture says, for both ways up, the likelier one first: [{q, near, name, like, lead}]. */
  name(pics, q, mirrored = false, colour = 1) {
    const out = [];
    for (const half of [0, 2]) {
      let r = q.map((_, i) => q[(i + half) % 4]);
      if (mirrored) r = [r[1], r[0], r[3], r[2]];
      const all = this.nearest(fingerprint(cut(pics, r, 80, 112), this.prints, colour)), near = all.filter((a) => this.cat.ofArt(a.art).length);
      if (!near.length) continue;
      const name = this.cat.name[this.cat.ofArt(near[0].art)[0]], other = near.find((a) => this.cat.name[this.cat.ofArt(a.art)[0]] !== name);
      out.push({ q: r, near, name, like: near[0].like, lead: near[0].like - (other?.like ?? all.at(-1).like) });
    }
    return out.sort((a, b) => b.like - a.like);
  }

  /** What the picture in an outline says. The outline may be the sleeve's: where that leaves a doubt, look a little further in. */
  says(pics, { q, sure }, mirrored = false, colour = 1) {
    let ways = this.name(pics, q, mirrored, colour);
    if (sure > CARD && ways[0]?.lead < SAFE) for (const rim of [0.02, 0.04]) {
      const M = fromUnit(q), inner = this.name(pics, [[rim, rim], [1 - rim, rim], [1 - rim, 1 - rim], [rim, 1 - rim]].map(([u, v]) => through(M, u, v)), mirrored, colour);
      if (inner[0]?.like > ways[0].like) ways = inner;
    }
    return ways;
  }

  /** What the top of the card says against every look its printings have (pack.py): a red, yellow or blue strip, a white or another border. */
  top(pics, q, looks) {
    const out = [0, 0, 0, 0, 0, 0], first = looks.has(1) || looks.has(2) || looks.has(3) ? 1 : 4;
    if (looks.size < 2) return out;
    const { d } = this.nets.run(first === 1 ? "pitch" : "border", { c: 3, h: 32, w: 40, d: whitened(cut(pics, q, 40, 32, [0, -0.03, 1, 0.15])) }), best = Math.max(...d.filter((_, i) => looks.has(first + i)));
    d.forEach((v, i) => { out[first + i] = Math.min(v - best, 0) * TOP; });
    return out;
  }

  /**
   * The printings the picture allows, best first, whether one of them is clear, and whether its small print was read. The
   * further off even the best small print is, the less all of it counts: blurred letters fit a short line better than a long one.
   * Printings without a number, alike but for the colours of their pictures, come in the order of those, but none of them is
   * clear. Where there is a number the colours do not count: the picture of a special foil has some that no photo shows.
   */
  printing(pics, m) {
    const cat = this.cat, options = [], met = new Set(), like = new Map(m.near.map((a) => [a.art, a.like]));
    for (const a of m.near) if (a.like >= m.like - ALIKE) for (const p of cat.ofArt(a.art)) if (cat.name[p] === m.name && !met.has(p)) {
      met.add(p);
      options.push({ p, like: a.like, score: PICTURE * a.like - (AGAIN.test(cat.numbers[p]) ? REPRINT : 0), foil: 0, read: 0 });
    }
    const several = new Set(options.map((o) => cat.print(o.p))).size > 1, fits = several || cat.line[options[0].p] === 1 || m.lead < SAFE ? this.reader.compare(pics, m.q, cat, options.map((o) => o.p)) : new Map();
    for (const o of options) { const f = fits.get(o.p); if (f) { o.foil = f.foil; o.read = f.score; } else if (f === null) o.read = UNREAD; }
    const weight = PRINT / (1 + Math.max(0, -Math.max(...options.map((o) => o.read))));
    const top = this.top(pics, m.q, new Set(options.map((o) => cat.top[o.p]))), against = (o) => top[cat.top[o.p]];
    for (const o of options) o.score += weight * o.read + against(o);
    const rank = new Map(options.map((o) => [o, o.score + (cat.line[o.p] ? 0 : PICTURE * ((like.get(cat.picture(o.p)) ?? m.near.at(-1).like) - o.like)) + COMMON * Math.log2(1 + cat.sellers(o.p))]));
    options.sort((a, b) => rank.get(b) - rank.get(a));                    // where nothing tells them apart, the printing most stores sell goes first, and the page asks
    const [best] = options, out = (o) => against(o) <= OUT && o.read < best.read + READ_LEAD;            // unless its small print says otherwise
    const other = options.filter((o) => cat.print(o.p) !== cat.print(best.p) && !out(o)).sort((a, b) => b.score - a.score)[0];
    return { options, clear: against(best) > OUT && (!other || best.score - other.score >= CLEAR), read: best.read >= READ };
  }

  /** For a picture spoiled by glare: the look-alike whose small print is there letter for letter, if there is one. */
  byNumber(pics, ways) {
    const cat = this.cat;
    for (const { near, q, like: top } of ways) {
      if (top < ways[0].like - 0.1) continue;                             // clearly upside down
      const like = new Map(near.flatMap((a) => [...cat.ofArt(a.art)].filter((p) => TELLING.has(cat.line[p])).map((p) => [p, a.like]))), options = [];
      for (const [p, f] of this.reader.compare(pics, q, cat, [...like.keys()], LETTERS)) if (f) options.push({ p, score: PICTURE * like.get(p) + f.score, foil: f.foil, read: f.score });
      options.sort((a, b) => b.score - a.score);
      const [best] = options, name = best && cat.name[best.p], other = options.find((o) => cat.name[o.p] !== name);
      if (best && best.read >= READ && (!other || best.score - other.score >= READ_LEAD)) return { q, options: options.filter((o) => cat.name[o.p] === name) };
    }
    return null;
  }

  /** The surest outlines among some places, each with what its picture says. */
  settle(pics, places, mirrored = false) {
    return apartOnly(places.map((a) => this.lineUp(pics, a.q)), 0.4).map((a) => ({ ...a, ways: this.says(pics, a, mirrored) }));
  }

  /** A second try where the picture names no card, or only just: two cards on their side, a card known by its number, the front card of a stack. */
  again(pics, a, mirrored) {
    if (a.sure <= CARD || a.ways[0]?.lead >= SURE) return [a];
    const pair = this.inPair(pics, a.q, mirrored);
    if (pair.length) return pair;
    if (known(a)) return [a];
    const read = side(a.q[0], a.q[3]) < LEGIBLE ? null : this.byNumber(pics, a.ways);
    return [read ? { ...a, read } : this.inStack(pics, a.q, mirrored) ?? this.inOddLight(pics, a, mirrored) ?? a];
  }

  /** Under the shine of a foil or a coloured lamp the lines of a picture can still name the card. */
  inOddLight(pics, a, mirrored) {
    const ways = a.ways[0]?.lead < MAYBE ? this.says(pics, a, mirrored, FADED) : [];
    return ways[0]?.lead >= LEAD ? { ...a, ways, faded: true } : null;
  }

  /** Two cards on their side, one above the other, have the shape of one card. */
  inPair(pics, [a, b, c, d], mirrored) {
    const l = between(a, d, 0.5), r = between(b, c, 0.5);
    return this.settle(pics, [[l, a, b, r], [d, l, r, c]].map((q) => ({ q })), mirrored).filter(known);
  }

  /** In a stack the edge of a card behind is easily taken for the front card's own: look again from further in. */
  inStack(pics, [a, b, c, d], mirrored) {
    for (const q of [[between(a, d, 0.12), between(b, c, 0.12), c, d], [a, b, between(c, b, 0.12), between(d, a, 0.12)]]) {
      const other = this.lineUp(pics, q);
      other.ways = this.name(pics, other.q, mirrored);
      if (known(other)) return other;
    }
    return null;
  }

  /**
   * Finds and names every card. pic: {w, h, d} in RGBA bytes. tell(step, value) hears of the places found, then of every card.
   * A card is "sure", "check" (this card, but look at the printing) or "unknown" (choose between names). quick: large cards only.
   */
  scan(pic, tell = () => {}, quick = false) {
    const pics = levels(pic), count = (list) => list.filter(known).length, wide = Math.max(pic.w, pic.h);
    let found = this.find(pics, quick), mirrored = false;
    const wides = found.map((a) => side(a.q[0], a.q[1])).sort((a, b) => a - b), small = !quick && wides.length && wides[wides.length >> 1] < wide / 5.5;
    if (small) found = apartOnly([...found, ...this.findSmall(pics)], 0.4);
    let places = this.settle(pics, found);
    if (!quick && !count(places)) {                                       // no card yet: they are smaller than they seemed, or one fills the photo
      const other = this.settle(pics, [...found, ...(small ? [] : this.findSmall(pics)), ...this.middle(pics)]);
      if (count(other) || !places.length) places = other;
    }
    const real = places.filter((a) => a.sure > CARD).length;
    if (real > 2 && real > 2 * count(places)) {                           // a selfie camera flips the picture: try it the other way round
      const other = places.map((a) => ({ ...a, ways: this.says(pics, a, true) }));
      if (count(other) > count(places) + 2) { places = other; mirrored = true; }
    }
    places = places.flatMap((a) => this.again(pics, a, mirrored));
    const named = places.filter(known).map((a) => a.q);
    places = apartOnly(places.map((a) => ({ ...a, sure: known(a) ? 100 + a.sure : a.sure })), 0.4).map((a) => ({ ...a, sure: a.sure % 100 })).filter((a) => known(a) || covered(a.q, named) < COVERED);
    tell("places", places.map((a) => a.q));
    const cards = [];
    for (const a of places) {
      const m = a.ways[0], card = { q: m?.q ?? a.q, like: m?.like ?? 0, lead: m?.lead ?? 0, outline: a.sure, mirrored, state: "unknown", options: [], foil: 0 };
      if (!m || a.sure <= CARD && m.lead < LEAD) continue;                // neither the outline nor the picture says "card"
      if (a.read) {
        Object.assign(card, { state: "sure", q: a.read.q, options: a.read.options, foil: a.read.options[0].foil, by: "number" });
      } else if (known(a) || a.sure > CARD && m.lead >= MAYBE) {
        const { options, clear, read } = this.printing(pics, m);
        Object.assign(card, { state: known(a) && clear && (read || m.lead >= SAFE && !a.faded && !odd(m.q, named)) ? "sure" : "check", options, foil: options[0].foil });
      } else {
        const seen = new Set();
        for (const n of m.near) { const p = this.cat.ofArt(n.art)[0]; if (!seen.has(this.cat.name[p]) && seen.size < 5) { seen.add(this.cat.name[p]); card.options.push({ p, score: n.like, foil: 0 }); } }
      }
      cards.push(card);
      tell("card", card);
    }
    return { cards: inOrder(cards), pics };
  }
}

/** The way people read a page: rows from the top, each from the left, seen from the way most cards are turned. */
export function inOrder(cards) {
  let ux = 0, uy = 0, down = 0;                                           // to the right; down is a quarter turn on from it, or back in a mirrored photo
  for (const { q } of cards) { const d = side(q[0], q[1]) || 1; ux += (q[1][0] - q[0][0]) / d; uy += (q[1][1] - q[0][1]) / d; }
  for (const { q } of cards) down += Math.sign((q[3][1] - q[0][1]) * ux - (q[3][0] - q[0][0]) * uy);
  const n = Math.hypot(ux, uy) || 1, m = down < 0 ? -n : n, tall = cards.map(({ q }) => side(q[0], q[3])).sort((a, b) => a - b)[cards.length >> 1];
  const at = new Map(cards.map((c) => { const [x, y] = middle(c.q); return [c, [(x * ux + y * uy) / n, (y * ux - x * uy) / m]]; })), rows = [];
  for (const c of [...cards].sort((a, b) => at.get(a)[1] - at.get(b)[1])) {
    const row = rows.at(-1);
    if (row && at.get(c)[1] - row.y < tall / 2) row.cards.push(c); else rows.push({ y: at.get(c)[1], cards: [c] });
  }
  rows.forEach((r, i) => { r.cards.sort((a, b) => at.get(a)[0] - at.get(b)[0]).forEach((c, j) => { c.row = i + 1; c.column = j + 1; }); });
  return rows.flatMap((r) => r.cards);
}
