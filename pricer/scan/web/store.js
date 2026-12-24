// What the page remembers on this device: the cards scanned so far (with their pictures) and the settings.

const DEFAULTS = { mode: "sell", finish: "plain", condition: "NM", copies: 1, share: 60, fold: 0, look: 20, sound: true, buzz: true };

export const settings = { ...DEFAULTS, ...JSON.parse(localStorage.getItem("pricer.scan") ?? "{}") };

export function saveSettings(change) {
  Object.assign(settings, change);
  localStorage.setItem("pricer.scan", JSON.stringify(settings));
}

let opened;

/** One browser database with one table: {id, order, ...} for photos and cards. */
function table(mode) {
  opened ??= new Promise((done, fail) => {
    const r = indexedDB.open("pricer-scan", 1);
    r.onupgradeneeded = () => r.result.createObjectStore("batch", { keyPath: "id" });
    r.onsuccess = () => done(r.result);
    r.onerror = () => fail(r.error);
  });
  return opened.then((db) => db.transaction("batch", mode).objectStore("batch"));
}

const settle = (r) => new Promise((done, fail) => { r.onsuccess = () => done(r.result); r.onerror = () => fail(r.error); });

export const keep = async (row) => settle((await table("readwrite")).put(row));
export const drop = async (id) => settle((await table("readwrite")).delete(id));
export const dropAll = async () => settle((await table("readwrite")).clear());
export const kept = async () => settle((await table("readonly")).getAll());
