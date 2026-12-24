// Checks the rules of the scan page's batch without a browser: node scan_batch.mjs <pricer/scan/web/batch.js>

import assert from "node:assert/strict";
import { pathToFileURL } from "node:url";

const { alsoAnswered, chosen, doubtful, finishOf, folded, line, offer, otherFinishes, report, seenBefore, status, table, totals, twins } = await import(pathToFileURL(process.argv[2]));

const cost = (low, next = 0, bid = 0) => ({ low, next, bid, stores: low ? 1 : 0 });
const printing = (set, number, low, more = {}) => ({
  p: `${set}${number}`, game: "mtg", name: "Price of Progress", set, setName: set.toUpperCase(), number, print: `${set} ${number}`, edition: "", variant: "", label: "",
  finishes: ["nonfoil", "foil"], prices: { nonfoil: cost(low), foil: cost(low * 3) }, score: 10, ...more,
});
let made = 0;
const card = (options, state = "sure", more = {}) => ({ id: `c${++made}`, photo: "one", options, pick: 0, finish: "nonfoil", condition: "NM", qty: 1, done: false, row: 1, column: made, said: { state, options }, ...more });
const settings = { mode: "sell", look: 20, fold: 1, share: 60 };

const rules = {
  "a reprint with the same small print is a question only when its price is another"() {
    const original = printing("exo", "95", 1200), list = (low) => printing("plst", "EXO-95", low, { print: "exo 95", score: 9.5 });
    const { mark, ask, from } = status(card([original, list(600), printing("exo", "12", 100)]), settings);
    assert.deepEqual([mark, from.map((o) => o.number)], ["check", ["95", "EXO-95"]]);
    assert.match(ask, /The List has a small symbol/);
    assert.equal(status(card([original, list(800)]), settings).mark, "sure");
    assert.equal(status(card([original, list(0)]), settings).mark, "sure");                // no store sells it: nothing to compare
    assert.equal(status(card([original, list(600)], "sure", { done: true }), settings).mark, "sure");
    assert.equal(twins(card([original, printing("exo", "95z", 90000, { print: "exo 95" })])).length, 0);
    assert.equal(twins(card([original, printing("exo", "95", 5000, { variant: "other picture", score: 6 })])).length, 0);
    assert.match(status(card([printing("pdsk", "157p", 900, { print: "dsk 157" }), printing("dsk", "157", 300, { print: "dsk 157" })]), settings).ask, /promo has a date or a symbol/);
    assert.equal(status(card([original, list(700)], "sure", { finish: "foil" }), settings).mark, "check");      // A$36 against A$21
  },
  "a card asks for its printing, or for a second look when it is dear"() {
    const cheap = printing("exo", "95", 300), dear = printing("lea", "1", 2500);
    assert.deepEqual(status(card([cheap], "check"), settings), { mark: "check", ask: "Which printing is it?", from: [cheap] });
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
