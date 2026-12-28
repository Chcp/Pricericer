// Compiles pricer/scan/web/kernels.wat to kernels.wasm. Needs the package "wabt": npm install wabt, then node tools/scan/kernels.mjs
import fs from "node:fs";
import wabt from "wabt";

const at = new URL("../../pricer/scan/web/kernels.wat", import.meta.url);
const module = (await wabt()).parseWat("kernels.wat", fs.readFileSync(at, "utf8"), { simd: true });
module.validate();
const { buffer } = module.toBinary({});
fs.writeFileSync(new URL("kernels.wasm", at), buffer);
console.log(`kernels.wasm: ${buffer.length} bytes`);
