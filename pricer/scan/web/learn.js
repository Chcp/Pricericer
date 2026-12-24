// New sets: Pricer fetches their pictures, this page turns each into a fingerprint, and Pricer keeps those. Nothing for the
// person to do; it runs once per new card, quietly, while the page is open.

import { ask } from "./app.js";

const BATCH = 50;                                                         // fingerprints to hand over at a time

let running = false;

export async function learn() {
  if (running) return;
  running = true;
  try {
    const list = await (await fetch("api/unseen")).json();
    let prints = [];
    for (const [i, id] of list.entries()) {
      const r = await fetch(`api/fresh/${id}`);
      if (r.ok) {
        const bitmap = await createImageBitmap(await r.blob()).catch(() => null);
        if (bitmap) prints.push([id, await ask("fingerprint", { bitmap }, null, [bitmap])]);
      }
      if (prints.length && (prints.length >= BATCH || i === list.length - 1)) {
        await fetch("api/prints", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(prints) });
        prints = [];
      }
    }
  } catch { /* Pricer was closed or the PC is offline; it goes on the next time the page opens. */ }
  running = false;
}
