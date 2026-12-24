// New sets: Pricer fetches their pictures, this page turns each into a fingerprint, and Pricer keeps those. Nothing for the
// person to do; it runs once per new card, quietly, while the page is open.

import { ask, load } from "./app.js";

const BATCH = 50;                                                         // fingerprints to hand over at a time

let running = false;

export async function learn() {
  if (running) return;
  running = true;
  try {
    let prints = [], kept = 0;
    const hand = async () => {
      if (!prints.length) return;
      await fetch("api/prints", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(Object.fromEntries(prints)) });
      kept += prints.length;
      prints = [];
    };
    for (const card of await (await fetch("api/unseen")).json()) {
      const r = await fetch(`api/fresh?${new URLSearchParams({ card })}`);
      const bitmap = r.ok ? await createImageBitmap(await r.blob()).catch(() => null) : null;
      if (bitmap) prints.push([card, await ask("fingerprint", { bitmap }, null, [bitmap])]);
      if (prints.length >= BATCH) await hand();
    }
    await hand();
    if (kept) await load();                                               // from now on they are recognised
  } catch { /* Pricer was closed or the PC is offline; it goes on the next time the page opens. */ }
  running = false;
}
