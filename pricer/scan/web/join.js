// A second photo of the same cards, taken from another side: what it shows better than the first. No page code in here.

import { STAR, chosen, finishOf, identity, seen } from "./batch.js";

const WORTH = { unknown: 0, check: 1, sure: 2 };

const middle = (q) => [0, 1].map((i) => q.reduce((sum, p) => sum + p[i], 0) / 4);
const apart = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1]);

/** Whether a point lies within four corners. */
function within(q, [x, y]) {
  const sides = q.map(([ax, ay], i) => { const [bx, by] = q[(i + 1) % 4]; return (bx - ax) * (y - ay) > (by - ay) * (x - ax); });
  return sides.every((s) => s === sides[0]);
}

/** The map (shift, turn, stretch and slant) that brings the first point of every pair closest to its second. */
function fitted(pairs) {
  const mean = (list) => [0, 1].map((i) => list.reduce((sum, p) => sum + p[i], 0) / list.length), from = mean(pairs.map(([a]) => a)), to = mean(pairs.map(([, b]) => b));
  let xx = 0, xy = 0, yy = 0, xu = 0, yu = 0, xv = 0, yv = 0;
  for (const [a, b] of pairs) {
    const x = a[0] - from[0], y = a[1] - from[1], u = b[0] - to[0], v = b[1] - to[1];
    xx += x * x; xy += x * y; yy += y * y; xu += x * u; yu += y * u; xv += x * v; yv += y * v;
  }
  const d = xx * yy - xy * xy;
  const [a, b, c, e] = [xu * yy - yu * xy, yu * xx - xu * xy, xv * yy - yv * xy, yv * xx - xv * xy].map((k) => k / d);
  return ([x, y]) => [to[0] + a * (x - from[0]) + b * (y - from[1]), to[1] + c * (x - from[0]) + e * (y - from[1])];
}

/** From places on the new photo to places on the old one, by the corners of the cards that each shows once; null if most cards lie elsewhere now. */
function across(fresh, old) {
  const once = (cards) => { const by = new Map(); for (const c of cards.filter(chosen)) by.set(seen(c), by.has(seen(c)) ? null : c.q); return by; };
  const there = once(old);
  let pairs = [...once(fresh)].filter(([name, q]) => q && there.get(name)).map(([name, q]) => [q, there.get(name)]);
  const least = Math.max(3, pairs.length * 2 / 3);
  while (pairs.length >= least) {
    const map = fitted(pairs.flatMap(([p, q]) => p.map((corner, i) => [corner, q[i]])));
    const off = ([p, q]) => (within(q, map(middle(p))) ? 0 : apart(map(middle(p)), middle(q))), worst = pairs.reduce((a, b) => (off(b) > off(a) ? b : a));
    if (!off(worst)) return map;
    pairs = pairs.filter((p) => p !== worst);                             // two copies of a card, of which each photo named another one
  }
  return null;
}

/** The printings that two photos of a card ask about, the one that suits both best first. */
function together(a, b) {
  const [one, two] = [a, b].map(({ options }) => { const of = new Map(options.map((o) => [o.p, o.score])), least = Math.min(...of.values()); return (o) => of.get(o.p) ?? least; });
  return [...new Map([...b.options, ...a.options].map((o) => [o.p, o])).values()].map((o) => ({ ...o, score: (one(o) + two(o)) / 2 })).sort((x, y) => y.score - x.score);
}

/**
 * What the cards of a new photo add to an older photo and its cards: {changes: [[card, what to change on it]], better}. The
 * card is one of the old photo's, or a new one that it does not show. `better` counts those that gain by more than the order
 * of their printings. What the person has answered stays.
 */
export function join(fresh, photo, old) {
  const map = across(fresh, old), changes = [], taken = new Set();
  let better = 0, order = Math.max(...old.map((c) => c.order));
  for (const c of map ? fresh.filter(chosen) : []) {
    const q = c.q.map(map), at = middle(q), was = old.filter((o) => !taken.has(o) && (within(o.q, at) || within(q, middle(o.q)))).sort((a, b) => apart(middle(a.q), at) - apart(middle(b.q), at))[0];
    const now = chosen(c), before = was && chosen(was), finish = (printing) => finishOf(printing, c.said.foil >= STAR ? "foil" : (was ?? photo).finish);
    if (!was) {
      changes.push([c, { photo: photo.id, order: order += 0.001, q, finish: finish(now), condition: photo.condition, qty: photo.copies }]);
      better++;
      continue;
    }
    taken.add(was);
    if (was.done) continue;
    const gain = WORTH[c.said.state] - WORTH[was.said.state], asks = (options) => ({ options, pick: 0, finish: finish(options[0]), said: { ...was.said, state: "check", options: options.slice(0, 5).map(identity) } });
    if (gain > 0) { changes.push([was, { options: c.options, pick: c.pick, finish: finish(now), said: c.said, picture: c.picture }]); better++; }
    if (gain === 0 && c.said.state === "check" && now.name === before.name) changes.push([was, asks(together(was, c))]);
    if (gain === 0 && c.said.state === "sure" && now.print !== before.print) { changes.push([was, asks([before, now, ...was.options.filter((o) => o.p !== before.p && o.p !== now.p)])]); better++; }
  }
  return { changes, better };
}
