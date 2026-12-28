// Runs the small recognisers: which places in a photo hold a card, where its corners are, and what its small print says.
// The weights are whole numbers from -127 to 127 with one scale per output channel. The inner loops are in kernels.wat;
// everything they touch lies in one WebAssembly memory: first the weights, then the numbers of the layer at work.

const QUERY = 8192;                                                       // a fingerprint's numbers (-1 to 1) as whole numbers

export class Nets {
  /** file: nets.bin as data.js opens it. wasm: the bytes of kernels.wasm. */
  static async create(file, wasm) {
    return new Nets(file, (await WebAssembly.instantiate(wasm)).instance.exports);
  }

  constructor(file, kernels) {
    this.k = kernels;
    this.head = file.head;
    this.free = 16;
    this.f = new Float32Array(kernels.memory.buffer);
    for (const net of Object.values(file.head.nets)) for (const l of net.layers) {
      const whole = file.get(l.w), scale = file.get(l.k), each = whole.length / l.o, at = this.room(whole.length);
      for (let o = 0, p = 0; o < l.o; o++) for (let i = 0; i < each; i++, p++) this.f[at / 4 + p] = whole[p] * scale[o];
      l.at = at;
      l.bias = file.get(l.b);
    }
    this.start = this.free;
  }

  /** Room for n numbers (their address in bytes); the loops may write up to three numbers more. */
  room(n) {
    const at = this.free, { memory } = this.k;
    this.free = at + (n * 4 + 31 & ~15);
    if (this.free > memory.buffer.byteLength) memory.grow(Math.ceil((this.free - memory.buffer.byteLength) / 65536) + 64);
    if (this.f.buffer !== memory.buffer) this.f = new Float32Array(memory.buffer);
    return at;
  }

  /** Runs one of the nets. x: {c, h, w, d} with d a Float32Array, channel by channel. */
  run(name, x) {
    const { k } = this;
    let t = { c: x.c, h: x.h, w: x.w, at: this.room(x.d.length) }, kept = null;
    this.f.set(x.d, t.at / 4);
    for (const l of this.head.nets[name].layers) {
      if (l.keep) kept = t;
      t = l.t === "fc" ? this.full(l, t) : l.g ? this.window(l, t) : this.pointwise(l, l.h * l.v === 1 ? t : this.spread(l, t));
      const n = t.c * t.h * t.w;
      if (l.a) k.relu(t.at, n);
      if (l.r) k.add(t.at, kept.at, n);
    }
    const d = this.f.slice(t.at / 4, t.at / 4 + t.c * t.h * t.w);
    this.free = this.start;
    return { c: t.c, h: t.h, w: t.w, d };
  }

  /** The next layer's numbers, starting from its bias. */
  layer(l, h, w) {
    const at = this.room(l.o * h * w), n = h * w;
    for (let o = 0; o < l.o; o++) this.f.fill(l.bias[o], at / 4 + o * n, at / 4 + (o + 1) * n);
    return { c: l.o, h, w, at };
  }

  full(l, x) {
    const y = this.layer(l, 1, 1), { f } = this, a = x.at / 4, W = l.at / 4;
    for (let o = 0; o < l.o; o++) { let s = 0; for (let i = 0; i < l.i; i++) s += f[W + o * l.i + i] * f[a + i]; f[y.at / 4 + o] += s; }
    return y;
  }

  /** Every output is a mix of all channels at the same place. */
  pointwise(l, x) {
    const y = this.layer(l, x.h, x.w), n = x.h * x.w, { k, f } = this, eights = x.c & ~7;
    for (let o = 0; o < l.o; o++) {
      const to = y.at + 4 * o * n, W = l.at + 4 * o * x.c;
      for (let i = 0; i < eights; i += 8) k.mix(to, x.at + 4 * i * n, n, W + 4 * i, n);
      for (let i = eights; i < x.c; i++) k.row(to, x.at + 4 * i * n, f[W / 4 + i], n, 1);
    }
    return y;
  }

  /** Zeros round the edges, as many as the layer wants. */
  padded(x, [p, q]) {
    if (!p && !q) return x;
    const h = x.h + 2 * p, w = x.w + 2 * q, at = this.room(x.c * h * w), { f } = this, a = x.at / 4, b = at / 4;
    f.fill(0, b, b + x.c * h * w);
    for (let c = 0; c < x.c; c++) for (let y = 0; y < x.h; y++) { const from = a + (c * x.h + y) * x.w; f.copyWithin(b + (c * h + y + p) * w + q, from, from + x.w); }
    return { c: x.c, h, w, at };
  }

  /** How a layer's window steps over its padded input. */
  steps(l, x0) {
    const x = this.padded(x0, l.p), [sy, sx] = l.s, [dy, dx] = l.d;
    return { x, sy, sx, dy, dx, h: Math.floor((x.h - (l.h - 1) * dy - 1) / sy) + 1, w: Math.floor((x.w - (l.v - 1) * dx - 1) / sx) + 1 };
  }

  /** Every place in the window as a channel of its own, so that a layer that mixes windows and channels becomes a pointwise one. */
  spread(l, x0) {
    const { x, sy, sx, dy, dx, h, w } = this.steps(l, x0), c = l.i * l.h * l.v, at = this.room(c * h * w), { f } = this;
    let to = at / 4;
    for (let i = 0; i < l.i; i++) for (let v = 0; v < l.h; v++) for (let u = 0; u < l.v; u++) for (let r = 0; r < h; r++) {
      let from = x.at / 4 + (i * x.h + r * sy + v * dy) * x.w + u * dx;
      for (const end = to + w; to < end; from += sx) f[to++] = f[from];
    }
    return { c, h, w, at };
  }

  /** A layer that looks at a small window of each channel by itself. */
  window(l, x0) {
    const { x, sy, sx, dy, dx, h, w } = this.steps(l, x0), y = this.layer(l, h, w), { f, k } = this;
    for (let c = 0, n = l.at / 4; c < l.o; c++) for (let v = 0; v < l.h; v++) for (let u = 0; u < l.v; u++, n++) {
      const weight = f[n];
      for (let r = 0; r < h; r++) k.row(y.at + 4 * (c * h + r) * w, x.at + 4 * ((c * x.h + r * sy + v * dy) * x.w + u * dx), weight, w, sx);
    }
    return y;
  }

  /** Keeps lists of fingerprints (64 whole numbers each) in the same memory for `likeness`, one list after the other. */
  hold(lists, scale) {
    const length = lists.reduce((n, l) => n + l.length, 0), at = this.room(length / 4), rows = length / 64, query = this.room(32), out = this.room(rows), all = new Int8Array(this.k.memory.buffer);
    let to = at;
    for (const l of lists) { all.set(l, to); to += l.length; }
    this.start = this.free;
    this.prints = { at, rows, query, out, scale };
  }

  /** How like a fingerprint every known picture is, from -1 to 1 times `unit`. Good until the next call. */
  likeness(f) {
    const { at, rows, query, out, scale } = this.prints, { buffer } = this.k.memory, q = new Int16Array(buffer, query, 64);
    f.forEach((v, i) => { q[i] = Math.round(v * QUERY); });
    this.k.dots(out, query, at, rows);
    return { all: new Int32Array(buffer, out, rows), unit: QUERY * scale };
  }
}
