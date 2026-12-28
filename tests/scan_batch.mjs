// Checks the rules of the scan page's batch without a browser: node scan_batch.mjs <pricer/scan/web>

import assert from "node:assert/strict";
import { pathToFileURL } from "node:url";

const { alsoAnswered, chosen, doubtful, finishOf, folded, line, offer, otherFinishes, report, seenBefore, status, table, totals, twins } = await import(pathToFileURL(`${process.argv[2]}/batch.js`));
const { join } = await import(pathToFileURL(`${process.argv[2]}/join.js`));

const cost = (low, next = 0, bid = 0) => ({ low, next, bid, stores: low ? 1 : 0 });
const printing = (set, number, low, more = {}) => ({
  p: `${set}${number}`, game: "mtg", name: "Price of Progress", set, setName: set.toUpperCase(), number, print: `${set} ${number}`, edition: "", variant: "", label: "",
  finishes: ["nonfoil", "foil"], prices: { nonfoil: cost(low), foil: cost(low * 3) }, score: 10, ...more,
});
let made = 0;
const card = (options, state = "sure", more = {}) => ({ id: `c${++made}`, photo: "one", options, pick: 0, finish: "nonfoil", condition: "NM", qty: 1, done: false, row: 1, column: made, said: { state, options }, ...more });
const settings = { mode: "sell", look: 20, fold: 1, share: 60 };

/** A page of 3 by 3 cards named A to I. On the second photo it lies on its side, a little further away, with its cards in another order. */
const page = (photo, change = {}) => {
  const cards = [..."ABCDEFGHI"].map((name, i) => {
    const x = 0.1 + (i % 3) * 0.3, y = 0.1 + Math.floor(i / 3) * 0.3, q = [[x, y], [x + 0.2, y], [x + 0.2, y + 0.25], [x, y + 0.25]], one = printing("a", String(i), 100, { name });
    return card([one], "sure", { photo, order: i, q: photo === "one" ? q : q.map(([u, v]) => [0.9 - 0.8 * v, 0.1 + 0.7 * u]), finish: "nonfoil", ...change[name]?.(one) });
  });
  return photo === "one" ? cards : cards.reverse();
};
const asks = (...options) => () => ({ options, said: { state: "check", options } }), lost = () => ({ options: [], pick: -1, said: { state: "unknown", options: [] } });
const first = { id: "one", finish: "plain", condition: "LP", copies: 2 };

const rules = {
  "a reprint with the same small print is a question only when its price is another"() {
    const original = printing("exo", "95", 1200), list = (low) => printing("plst", "EXO-95", low, { print: "exo 95", score: 9.5 });
    const { mark, ask, from } = status(card([original, list(600), printing("exo", "12", 100)]), settings);
    assert.deepEqual([mark, from.map((o) => o.number)], ["check", ["95", "EXO-95"]]);
    assert.match(ask, /The List has a small symbol/);
    assert.equal(status(card([original, list(800)]), settings).mark, "sure");
    assert.equal(status(card([original, list(0)]), settings).mark, "sure");                // no store sells it: nothing to compare
    assert.equal(status(card([original, list(600)], "sure", { done: true }), settings).mark, "sure");
    assert.equal(twins(card([original, printing("exo", "95", 5000, { variant: "other picture", score: 6 })])).length, 0);
    assert.match(status(card([printing("pdsk", "157p", 900, { print: "dsk 157" }), printing("dsk", "157", 300, { print: "dsk 157" })]), settings).ask, /promo has a date or a symbol/);
    assert.equal(status(card([original, list(700)], "sure", { finish: "foil" }), settings).mark, "check");      // A$36 against A$21
  },
  "a printing that also exists as a numbered copy is always a question"() {
    const numbered = printing("brr", "77z", 0, { print: "brr 77", score: 9.5 }), both = [printing("brr", "77", 500), numbered], { mark, ask, from } = status(card(both), settings);
    assert.deepEqual([mark, from.map((o) => o.number)], ["check", ["77", "77z"]]);         // no store sells one, which says nothing about its worth
    assert.match(ask, /number such as 123\/500/);
    assert.equal(status(card(both, "sure", { done: true }), settings).mark, "sure");
    assert.equal(status(card([numbered]), settings).mark, "sure");
    const cards = [card([printing("brr", "12", 100), printing("bro", "3", 100)], "check"), card([printing("bro", "9", 100), ...both], "check"), card([printing("bro", "8", 100), printing("brr", "13", 100)], "check")];
    assert.deepEqual(alsoAnswered(cards, cards[0], settings), [[cards[2], 1]]);            // an answer for the set does not settle it
  },
  "a card asks for its printing, or for a second look when it is dear"() {
    const cheap = printing("exo", "95", 300), dear = printing("lea", "1", 2500);
    assert.deepEqual(status(card([cheap], "check"), settings), { mark: "check", ask: "Is it this one?", from: [cheap] });
    assert.deepEqual(Object.keys(status(card([dear]), settings)), ["mark", "ask"]);
    assert.equal(status(card([dear]), { ...settings, look: 0 }).mark, "sure");
    assert.equal(status(card([dear], "unknown", { pick: -1 }), settings).mark, "unknown");
  },
  "totals, offers and folding"() {
    const cards = [card([printing("a", "1", 1000)], "sure", { qty: 3 }), card([printing("b", "2", 50)]), card([printing("c", "3", 0)]), card([printing("d", "4", 400)], "check"), card([], "unknown", { pick: -1 })];
    assert.deepEqual(totals(cards, settings), { cards: 6, low: 3450, offer: 3 * 600 + 30 + 240, open: 2, unpriced: 1 });
    assert.deepEqual(cards.map((c) => c.pick < 0 ? null : folded(c, settings)), [false, true, false, false, null]);
    assert.equal(offer(card([printing("a", "1", 333)]), settings), 200);
    assert.deepEqual(otherFinishes(cards[0]), [["foil", 3000]]);
    assert.ok(doubtful(cost(400, 1000)) && !doubtful(cost(600, 1000)) && !doubtful(cost(400)));
  },
  "the finish asked for, or the closest one"() {
    const foilOnly = printing("a", "1", 100, { finishes: ["etched"], prices: { etched: cost(100) } });
    assert.deepEqual([finishOf(printing("a", "1", 1), "plain"), finishOf(printing("a", "1", 1), "foil"), finishOf(foilOnly, "plain")], ["nonfoil", "foil", "etched"]);
  },
  "one answer settles the others from its set"() {
    const both = () => [printing("exo", "95", 300), printing("tmp", "10", 200)], cards = [card(both(), "check"), card(both(), "check"), card(both()), card(both(), "check", { done: true })];
    cards[0].pick = 1;
    assert.deepEqual(alsoAnswered(cards, cards[0], settings), [[cards[1], 1]]);
  },
  "a page photographed twice is noticed, two copies of a card are not"() {
    const page = (photo) => ["1", "2", "3", "4"].map((n) => card([printing("a", n, 100)], "sure", { photo }));
    assert.deepEqual(seenBefore(page("two"), page("one")), { photo: "one", same: 4 });
    assert.equal(seenBefore(page("two").slice(0, 2), page("one")), null);
    assert.equal(seenBefore(page("two"), page("one").slice(0, 2)), null);
  },
  "pages of the same cards in another colour are not the same page"() {
    const blue = (photo, colour) => ["1", "2", "3"].map((n) => card([printing("a", n, 100, { colour })], "check", { photo }));
    assert.equal(seenBefore(blue("two", "blue"), blue("one", "red")), null);
    assert.deepEqual(seenBefore(blue("two", "red"), blue("one", "red")), { photo: "one", same: 3 });
  },
  "a page is known again when glare hid most of it the first time"() {
    const glare = Object.fromEntries([..."ABCDEF"].map((name) => [name, lost]));
    assert.deepEqual(seenBefore(page("two"), page("one", glare)), { photo: "one", same: 3 });
    assert.equal(join(page("two"), first, page("one", glare)).better, 6);
    assert.equal(seenBefore(page("two"), page("one").slice(0, 3)), null);              // a photo of three of the cards
  },
  "a second photo fills in what the first left open"() {
    const other = printing("b", "7", 900, { name: "B" }), old = page("one", { B: (o) => asks(other, o)(), C: lost, D: (o) => ({ ...asks(other, o)(), done: true }) }), fresh = page("two", { A: lost, C: (o) => ({ ...asks(o, other)(), picture: "clear" }) });
    const { changes, better } = join(fresh, first, old);
    assert.equal(better, 2);
    assert.deepEqual(changes.map(([c, { options, pick, said }]) => [old.indexOf(c), options[pick].name, options[pick].number, said.state]), [[2, "C", "2", "check"], [1, "B", "1", "sure"]]);
    assert.equal(changes[0][1].picture, "clear");
  },
  "two photos that contradict each other make a question"() {
    const wrong = printing("z", "9", 5000, { name: "Z" }), { changes: [[c, what]], better } = join(page("two"), first, page("one", { E: () => ({ options: [wrong], said: { state: "sure", options: [wrong] } }) }));
    assert.deepEqual([better, what.options.map((o) => o.name), what.said.state], [1, ["Z", "E"], "check"]);
    assert.deepEqual(status({ ...c, ...what }, settings).ask, "Which card is it?");
    const [list, original] = ["plst", "a"].map((set) => printing(set, "4", 100, { name: "E", print: "a 4" }));
    assert.equal(join(page("two", { E: () => ({ options: [list] }) }), first, page("one", { E: () => ({ options: [original] }) })).changes.length, 0);       // the same small print
  },
  "two photos that both ask put the printing first that suits both"() {
    const [x, y, z] = ["x", "y", "z"].map((set) => (score) => printing(set, "1", 100, { name: "B", score }));
    const { changes: [[, what]], better } = join(page("two", { B: asks(z(9), y(8.5)) }), first, page("one", { B: asks(x(10), y(9.5), z(7)) }));
    assert.deepEqual([better, what.pick, what.options.map((o) => [o.set, o.score])], [0, 0, [["y", 9], ["x", 9.25], ["z", 8]].sort((a, b) => b[1] - a[1])]);
  },
  "a card that only the second photo shows joins the first"() {
    const { changes: [[c, what]], better } = join(page("two"), first, page("one").slice(0, 8));
    assert.deepEqual([better, chosen(c).name, what.photo, what.condition, what.qty, what.finish, what.order > 7], [1, "I", "one", "LP", 2, "nonfoil", true]);
    assert.deepEqual(what.q.map((p) => p.map((v) => +v.toFixed(3))), [[0.7, 0.7], [0.9, 0.7], [0.9, 0.95], [0.7, 0.95]]);
  },
  "photos whose cards lie in other places are not joined"() {
    const moved = page("two"), places = moved.map((c) => c.q);
    moved.forEach((c, i) => { c.q = places[(i * 4) % 9]; });
    assert.deepEqual(join(moved, first, page("one", { C: lost })), { changes: [], better: 0 });
  },
  "the test report counts a question as a question"() {
    const pair = [printing("exo", "95", 1200), printing("plst", "EXO-95", 300, { print: "exo 95" })], one = [printing("a", "1", 100)];
    const r = report([card(pair, "sure", { pick: 1, done: true }), card(one), card(one, "check"), card([], "unknown", { pick: -1 }), { ...card(one), said: null }]);
    assert.deepEqual([r.cards, r.sure, r.sureRight, r.check, r.checkRight, r.unknown], [4, 1, 1, 2, 1, 1]);
    assert.deepEqual(r.rows.map((x) => x.said.state), ["check", "sure", "check", "unknown"]);
  },
  "the saved list is safe to open in a sheet"() {
    const c = card([printing("a", "1", 1000, { name: "+2 Mace" })]), text = table([line(c, settings), { ...line(c, { ...settings, mode: "buy" }, "Page 1, row 2"), name: 'Say "hi", all' }]);
    assert.equal(text.split("\r\n")[1], "1,mtg,'+2 Mace,a,1,nonfoil,,,NM,,");
    assert.equal(text.split("\r\n")[2], '1,mtg,"Say ""hi"", all",a,1,nonfoil,,,NM,"Page 1, row 2",6');
    assert.equal(chosen(c).name, "+2 Mace");
  },
};
for (const [name, check] of Object.entries(rules)) {
  try { check(); } catch (e) { console.error(`${name}: ${e.message}`); process.exitCode = 1; }
}
