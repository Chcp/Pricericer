// The Scan page: photos in, a priced list out. This file holds the batch and what happens to it; view.js draws it.

import { STAR, alsoAnswered, chosen, finishOf, identity, line, money, price, report, seenBefore, status, table } from "./batch.js";
import { Camera } from "./camera.js";
import { $, note, say } from "./dom.js";
import { join } from "./join.js";
import { drop, dropAll, keep, kept, saveSettings, settings } from "./store.js";
import * as view from "./view.js";

const SHOWN = 1600;                                                       // pixels of the copy of a photo that stays on the page

export const batch = { photos: [], cards: [], info: null };

// ---- the scanner, on its own thread ----

const worker = new Worker("worker.js", { type: "module" }), waiting = new Map();
let asked = 0;
worker.onmessage = ({ data: { id, step, value, error } }) => {
  const w = waiting.get(id);
  if (step) { w.tell?.(step, value); return; }
  waiting.delete(id);
  if (error) w.fail(new Error(error)); else w.done(value);
};
worker.onerror = () => view.failed("The scanner could not start in this browser. Please update it, or open this page in Chrome or Edge.");
export const ask = (job, data = {}, tell = null, transfer = []) => new Promise((done, fail) => {
  waiting.set(++asked, { done, fail, tell });
  worker.postMessage({ id: asked, job, ...data }, transfer);
});

// ---- the batch ----

let made = 0;
const newId = () => `${Date.now().toString(36)}-${(++made).toString(36)}`;
export const photoOf = (card) => batch.photos.find((p) => p.id === card.photo);
export const cardsOf = (photo) => batch.cards.filter((c) => c.photo === photo.id);
/** The cards that count: a page that may be a repeat waits for an answer first. */
export const counted = () => batch.cards.filter((c) => !photoOf(c)?.held);

/** Changes a card, saves it and draws it again. */
export function change(card, what) {
  Object.assign(card, what);
  keep(card);
  view.drawCard(card);
  view.drawTotals();
}

/** The person says which printing a card is. */
export function choose(card, printing) {
  let pick = card.options.findIndex((o) => o.p === printing.p);
  if (pick < 0) { card.options.unshift(printing); pick = 0; }
  const wasOpen = status(card, settings).mark !== "sure";
  change(card, { pick, finish: finishOf(card.options[pick], card.finish), done: true });
  say(`${printing.name}, ${view.about(card)}, ${money(price(card).low)}`);
  const others = alsoAnswered(counted(), card, settings);
  if (others.length) note(`${view.setAnd(printing)} fits ${others.length} more`, others.length === 1 ? "Use it there too" : `Use it for all ${others.length}`, () => { for (const [c, i] of others) change(c, { pick: i, finish: finishOf(c.options[i], c.finish), done: true }); });
  if (wasOpen) view.nextQuestion(card);
}

export function remove(cards) {
  batch.cards = batch.cards.filter((c) => !cards.includes(c));
  for (const c of cards) drop(c.id);
  view.draw();
  view.forget(cards);
  const what = cards.length === 1 ? chosen(cards[0])?.name ?? "one place" : `${cards.length} cards`;
  note(`Removed ${what}`, "Undo", () => { batch.cards.push(...cards); cards.forEach(keep); view.draw(); });
}

export function removePhotos(photos) {
  const cards = photos.flatMap(cardsOf);
  batch.photos = batch.photos.filter((p) => !photos.includes(p));
  batch.cards = batch.cards.filter((c) => !cards.includes(c));
  for (const x of [...photos, ...cards]) drop(x.id);
  view.show(batch.photos.at(-1) ?? null);
  view.draw();
  view.forget([...photos, ...cards]);
  note(`Removed ${view.titleOf(...photos)}`, "Undo", () => { batch.photos.push(...photos); batch.photos.sort((a, b) => a.order - b.order); batch.cards.push(...cards); [...photos, ...cards].forEach(keep); view.show(photos.at(-1)); view.draw(); });
}

/** What a photo that repeats an earlier one shows better than that one. */
export function joined(photo) {
  const earlier = batch.photos.find((p) => p.id === photo.held.photo);
  return { earlier, ...(earlier ? join(cardsOf(photo), earlier, cardsOf(earlier)) : { changes: [], better: 0 }) };
}

/** Takes what a repeated photo shows better over into the earlier one, which then stands for both. */
export function improve(photo) {
  const { earlier, changes, better } = joined(photo), was = changes.map(([c]) => [c, { ...c }]), changed = changes.map(([c]) => c);
  for (const [c, what] of changes) { Object.assign(c, what); keep(c); }
  const gone = cardsOf(photo);
  batch.photos = batch.photos.filter((p) => p !== photo);
  batch.cards = batch.cards.filter((c) => !gone.includes(c));
  for (const x of [photo, ...gone]) drop(x.id);
  view.forget([photo, ...gone, ...changed]);
  view.show(earlier);
  view.draw();
  note(`Improved ${better} ${better === 1 ? "card" : "cards"} of ${view.titleOf(earlier)}`, "Undo", () => {
    for (const [c, before] of was) Object.assign(c, before);
    batch.photos.push(photo);
    batch.photos.sort((a, b) => a.order - b.order);
    batch.cards.push(...gone);
    [photo, ...gone, ...changed].forEach(keep);
    view.forget(changed);
    view.show(photo);
    view.draw();
  });
}

/** Finish, condition and copies for whole photos; it is also how the next photo starts. */
export function changePhotos(photos, what) {
  const { finish, condition, copies } = what;
  for (const photo of photos) {
    Object.assign(photo, what);
    keep(photo);
    for (const c of cardsOf(photo)) {
      if (finish) c.finish = chosen(c) ? finishOf(chosen(c), finish) : finish;
      if (condition) c.condition = condition;
      if (copies) c.qty = copies;
      keep(c);
    }
  }
  if (finish) saveSettings({ finish });
  if (condition) saveSettings({ condition });
  view.draw();
}

// ---- photos ----

const queue = [];
let busy = false, ready = null;

export function add(files) {
  const good = [...files].filter((f) => f.type.startsWith("image/"));
  if (good.length < files.length) note("Only photos can be scanned.");
  queue.push(...good);
  work();
}

async function work() {
  if (busy) return;
  busy = true;
  while (queue.length) {
    const file = queue.shift();
    try { await read(file); } catch (e) {
      if (e.name === "InvalidStateError") note(`${file.name ?? "That file"} could not be opened as a photo.`);
      else if (batch.info) { view.show(batch.photos.at(-1) ?? null); note(e.message); }
      else { queue.length = 0; view.failed(e.message); }                  // the card list did not load
    }
  }
  busy = false;
  view.drawTotals();
}

async function small(bitmap) {
  const k = Math.min(1, SHOWN / Math.max(bitmap.width, bitmap.height)), c = new OffscreenCanvas(Math.round(bitmap.width * k), Math.round(bitmap.height * k));
  c.getContext("2d").drawImage(bitmap, 0, 0, c.width, c.height);
  return { w: c.width, h: c.height, picture: await c.convertToBlob({ type: "image/jpeg", quality: 0.8 }) };
}

function newPhoto(picture) {
  return { id: newId(), kind: "photo", order: Date.now() + made / 1000, name: "", finish: settings.finish, condition: settings.condition, copies: 1, held: null, ...picture };
}

async function read(file) {
  const bitmap = await createImageBitmap(file), photo = newPhoto(await small(bitmap));
  view.reading(photo, queue.length);
  await ready;
  const start = performance.now(), { cards } = await ask("scan", { bitmap }, view.found, [bitmap]);
  take(photo, cards, performance.now() - start);
}

/** How many quarter turns to the right bring most cards of a photo upright. */
function upright(cards) {
  const turns = [0, 0, 0, 0];
  for (const { q: [a, , , d] } of cards) turns[(4 - Math.round(Math.atan2(a[0] - d[0], d[1] - a[1]) / (Math.PI / 2))) % 4]++;
  return turns.indexOf(Math.max(...turns));
}

/** Adds what the scanner found on a photo to the batch. */
export function take(photo, found, ms) {
  const cards = found.map((c, i) => ({
    id: newId(), kind: "card", photo: photo.id, order: photo.order + (i + 1) / 1000, q: c.q, row: c.row, column: c.column, options: c.options, pick: c.state === "unknown" ? -1 : 0,
    finish: c.state === "unknown" ? photo.finish : finishOf(c.options[0], c.foil >= STAR ? "foil" : photo.finish), condition: photo.condition, qty: photo.copies, done: false, picture: c.picture,
    said: { state: c.state, by: c.by ?? "picture", ms: Math.round(ms / found.length), like: c.like, lead: c.lead, foil: c.foil, prices: batch.info.prices, options: c.options.slice(0, 5).map(identity) },
  }));
  if (!cards.length) {
    view.show(photo);                                                     // look at it, but it is not part of the batch
    const heard = "No cards found. Fill the frame with them and try again";
    say(heard);
    note(`${heard}.`);
    signal(false);
    return;
  }
  photo.turn = upright(cards);
  photo.held = seenBefore(cards, counted());
  batch.photos.push(photo);
  batch.cards.push(...cards);
  [photo, ...cards].forEach(keep);
  view.show(photo);
  view.draw();
  const open = cards.filter((c) => status(c, settings).mark !== "sure").length;
  say(`${cards.length} ${cards.length === 1 ? "card" : "cards"}, ${open ? `${open} to check` : "all sure"}`);
  signal(!open);
}

/** Two short tones or one low one, and a short buzz. */
function signal(good) {
  if (settings.buzz) navigator.vibrate?.(good ? 40 : [40, 60, 40]);
  if (!settings.sound) return;
  const audio = signal.audio ??= new AudioContext(), t = audio.currentTime;
  (good ? [880, 1320] : [330]).forEach((f, i) => {
    const o = audio.createOscillator(), g = audio.createGain();
    o.frequency.value = f;
    g.gain.setValueAtTime(0.06, t + i * 0.09);
    g.gain.exponentialRampToValueAtTime(0.0005, t + i * 0.09 + 0.12);
    o.connect(g).connect(audio.destination);
    o.start(t + i * 0.09);
    o.stop(t + i * 0.09 + 0.13);
  });
}

/** A card typed instead of photographed. */
export function type(printing, finish, qty) {
  const card = { id: newId(), kind: "card", photo: null, order: Date.now() + made / 1000, q: null, options: [printing], pick: 0, finish: finishOf(printing, finish === "plain" ? settings.finish : finish), condition: settings.condition, qty, done: true, picture: null, said: null };
  batch.cards.push(card);
  keep(card);
  view.draw();
  say(`${printing.name}, ${view.about(card)}, ${money(price(card).low)}`);
}

// ---- out ----

const lines = () => counted().filter(chosen).sort((a, b) => a.order - b.order).map((c) => line(c, settings, view.placeOf(c)));

export function saveFile(name, text, type) {
  const file = new File([text], name, { type });
  if (matchMedia("(pointer: coarse)").matches && navigator.canShare?.({ files: [file] })) { navigator.share({ files: [file] }).catch(() => {}); return; }
  const a = document.createElement("a");
  a.href = URL.createObjectURL(file);
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 60000);
}

const day = () => new Date().toLocaleDateString("sv");
export const saveList = () => saveFile(`scan ${day()}.csv`, `\ufeff${table(lines())}`, "text/csv");
export const saveTest = () => saveFile(`scan test ${day()}.json`, JSON.stringify({ ...report(counted()), made: batch.info.made, prices: batch.info.prices, device: navigator.userAgent }, null, 1), "application/json");

async function send() {
  const cards = lines();
  try {
    const r = await fetch("api/send", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ mode: settings.mode, prices: batch.info.prices, cards }) });
    if (!r.ok) throw new Error(await r.text());
    const { lost } = await r.json();
    note(lost.length ? `Pricer has the list, but not these: ${lost.join(", ")}` : `Sent. The list is open in Pricer's Card list.`, "Start a new batch", startAgain);
  } catch (e) {
    note(e instanceof TypeError ? "Pricer does not answer. Is it open on the PC? Your cards are safe here." : e.message, "Save as a file", saveList);
  }
}

export async function startAgain() {
  const old = { photos: batch.photos, cards: batch.cards };
  Object.assign(batch, { photos: [], cards: [] });
  await dropAll();
  view.show(null);
  view.draw();
  view.forget([...old.photos, ...old.cards]);
  note("New batch", "Undo", () => { Object.assign(batch, old); [...old.photos, ...old.cards].forEach(keep); view.show(old.photos.at(-1) ?? null); view.draw(); });
}

// ---- start ----

/** The catalogue and prices, and yesterday's cards with today's prices. */
export async function load() {
  batch.info = await ask("load");
  view.loaded(batch.info);
  const old = batch.cards.filter((c) => c.made !== batch.info.made), printings = old.flatMap((c) => c.options);
  if (!old.length) return;
  const now = await ask("again", { list: printings });
  printings.forEach((o, i) => Object.assign(o, now[i] ?? { p: -1 }));     // the place in the old catalogue may be another card's now
  for (const c of old) { c.made = batch.info.made; keep(c); }
  view.draw();
}

async function start() {
  const rows = (await kept()).sort((a, b) => a.order - b.order);
  batch.photos = rows.filter((r) => r.kind === "photo");
  batch.cards = rows.filter((r) => r.kind === "card");
  const cams = await navigator.mediaDevices?.enumerateDevices?.().catch(() => []) ?? [], live = cams.some((d) => d.kind === "videoinput"), phone = matchMedia("(pointer: coarse)").matches;
  const camera = live ? new Camera($("stage"), { ask, take: (cards, picture, ms) => take(newPhoto(picture), cards, ms), small, closed: () => view.show(batch.photos.at(-1) ?? null) }) : null;
  view.start({ phone, camera });
  ready = load();
  ready.catch((e) => view.failed(e.message));

  $("choose").onclick = () => $("files").click();
  $("take").onclick = () => (camera && !phone ? camera.on ? camera.shoot() : ready.then(() => camera.start()) : $("shot").click());
  $("take").hidden = !phone && !camera;
  $("choose").classList.toggle("main", !phone && !camera);
  for (const id of ["files", "shot"]) $(id).onchange = (e) => { add(e.target.files); e.target.value = ""; };
  $("send").onclick = send;
  addEventListener("dragover", (e) => { e.preventDefault(); document.body.classList.add("drop"); });
  addEventListener("dragleave", (e) => { if (!e.relatedTarget) document.body.classList.remove("drop"); });
  addEventListener("drop", (e) => { e.preventDefault(); document.body.classList.remove("drop"); add(e.dataTransfer.files); });
  addEventListener("paste", (e) => { if (e.clipboardData.files.length) { e.preventDefault(); add(e.clipboardData.files); } });
}

start();
