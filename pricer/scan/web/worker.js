// The scanner on its own thread, so that the page never stops answering. Every message is {id, job, ...}; the answer
// carries the same id. While a photo is being read it also sends {id, step, value} for the places and cards as they come.

import { Catalogue, open, plainName } from "./data.js";
import { Nets } from "./nets.js";
import { parse } from "./quick.js";
import { Scanner } from "./scanner.js";
import { cut, fingerprint, levels } from "./vision.js";

const LONGEST = 4096;                                                     // more pixels than this read no better and cost memory
const MOST = 24;                                                          // printings to offer for one card; a basic land has hundreds
let scanner, cat;

async function bytes(url) {
  const r = await fetch(url);
  if (!r.ok) throw new Error(r.status === 503 ? await r.text() : `${url} did not load (${r.status}).`);
  return r.arrayBuffer();
}

/** The pixels of an ImageBitmap. */
function pixels(bitmap) {
  const k = Math.min(1, LONGEST / Math.max(bitmap.width, bitmap.height)), w = Math.round(bitmap.width * k), h = Math.round(bitmap.height * k);
  const g = new OffscreenCanvas(w, h).getContext("2d", { willReadFrequently: true });
  g.drawImage(bitmap, 0, 0, w, h);
  bitmap.close();
  return { w, h, d: g.getImageData(0, 0, w, h).data, k };
}

/** The card cut out of the photo and set upright, as a small JPEG. */
async function crop(pics, q, w = 180, h = 252) {
  const c = cut(pics, q, w, h), n = w * h, d = new Uint8ClampedArray(4 * n);
  for (let i = 0; i < n; i++) { d[4 * i] = c[i]; d[4 * i + 1] = c[i + n]; d[4 * i + 2] = c[i + 2 * n]; d[4 * i + 3] = 255; }
  const canvas = new OffscreenCanvas(w, h);
  canvas.getContext("2d").putImageData(new ImageData(d, w, h), 0, 0);
  return canvas.convertToBlob({ type: "image/jpeg", quality: 0.82 });
}

const jobs = {
  async load() {
    const [nets, prints, pack, kernels] = await Promise.all([bytes("../data/nets.bin"), bytes("../data/prints.bin"), bytes("api/pack"), bytes("kernels.wasm")]);
    if (!WebAssembly.validate(kernels)) throw new Error("This browser is too old for scanning. Please update it, then open this page again.");
    const read = await Nets.create(open(nets), kernels);
    cat = new Catalogue(open(pack));
    scanner = new Scanner(read, open(prints), cat);
    const { made, prices, sets, unseen } = cat.head;
    return { made, prices, unseen, printings: cat.size, sets: sets.map(({ game, code, name, year }) => ({ game, code, name, year })) };
  },

  /** Everything on a photo. quick: only what is large, for a live camera. */
  async scan({ bitmap, quick, crops = true }, tell) {
    const pic = pixels(bitmap), from = cat, share = (q) => q.map(([x, y]) => [x / pic.w, y / pic.h]), out = [];
    const { cards, pics } = scanner.scan(pic, (step, value) => tell(step, step === "places" ? value.map(share) : { q: share(value.q), state: value.state }), quick);
    for (const c of cards) out.push({
      ...c, q: share(c.q), options: c.options.slice(0, MOST).map((o) => ({ ...from.describe(o.p), score: o.score })), picture: crops ? await crop(pics, c.q) : null,
    });
    return { cards: out, w: pic.w, h: pic.h };
  },

  printings: ({ name }) => cat.printings(name).map((p) => cat.describe(p)),
  /** The fingerprint of a shop picture, as whole numbers. */
  fingerprint({ bitmap }) {
    const { w, h, d } = pixels(bitmap), f = fingerprint(cut(levels({ w, h, d }), [[0, 0], [w, 0], [w, h], [0, h]], 80, 112), scanner.prints);
    return [...f].map((v) => Math.round(v * scanner.scale));
  },

  /** What a typed line means: {printings, names, finish, qty}. */
  entry({ text, last }) {
    const e = parse(text, (game, set) => cat.bySet.has(`${game} ${set}`.toLowerCase()), last);
    if (e.number) return { ...e, printings: cat.at(e.game, e.set, e.number).map((p) => cat.describe(p)), names: [] };
    const names = cat.search(e.name), exact = names.find((n) => plainName(n) === plainName(e.name)) ?? (names.length === 1 ? names[0] : null);
    return exact ? { ...e, names: [], printings: jobs.printings({ name: exact }) } : { ...e, names, printings: [] };
  },

  /** The same printings with the prices of the file loaded now; null for one that is gone. */
  again: ({ list }) => list.map((o) => { const p = cat.at(o.game, o.set, o.number).find((q) => { const n = cat.describe(q); return n.name === o.name && n.edition === o.edition && n.variant === o.variant; }); return p === undefined ? null : cat.describe(p); }),
};

onmessage = async ({ data }) => {
  const { id, job } = data;
  try {
    postMessage({ id, value: await jobs[job](data, (step, value) => postMessage({ id, step, value })) });
  } catch (e) {
    postMessage({ id, error: e.message });
  }
};
