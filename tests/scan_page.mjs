// Runs the scan page's recogniser without a browser: node scan_page.mjs <pricer/scan/web> <folder with pack.bin and photo.rgb> <width> <height>

import fs from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";

const [web, folder, w, h] = process.argv.slice(2), load = (name) => import(pathToFileURL(path.join(web, name)));
const { Catalogue, open } = await load("data.js"), { Nets } = await load("nets.js"), { Scanner } = await load("scanner.js");
const file = (name) => { const b = fs.readFileSync(name); return open(b.buffer.slice(b.byteOffset, b.byteOffset + b.length)); };
const cat = new Catalogue(file(path.join(folder, "pack.bin"))), nets = await Nets.create(file(path.join(web, "../data/nets.bin")), fs.readFileSync(path.join(web, "kernels.wasm")));
const scanner = new Scanner(nets, file(path.join(web, "../data/prints.bin")), cat), rgb = fs.readFileSync(path.join(folder, "photo.rgb")), d = new Uint8ClampedArray(w * h * 4).fill(255);
for (let i = 0; i < w * h; i++) { d[4 * i] = rgb[3 * i]; d[4 * i + 1] = rgb[3 * i + 1]; d[4 * i + 2] = rgb[3 * i + 2]; }
const { cards } = scanner.scan({ w: +w, h: +h, d });
console.log(JSON.stringify(cards.map((c) => ({ state: c.state, row: c.row, column: c.column, foil: c.foil, lead: c.lead, options: c.options.map((o) => ({ p: o.p, score: o.score })) }))));
