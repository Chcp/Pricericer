// Picture work for the scanner: halving a photo, cutting a slanted card out of it, and the fingerprint a picture is looked up by.
// Coordinates are continuous: the first pixel covers 0 to 1, its middle is at 0.5.

/** The picture and its halves (mean of 2 x 2), until the longest side is 260 or less. pic: {w, h, d} with d in RGBA bytes. */
export function levels(pic) {
  const out = [pic];
  while (Math.max(out.at(-1).w, out.at(-1).h) > 260) {
    const a = out.at(-1), w = a.w >> 1, h = a.h >> 1, d = new Uint8ClampedArray(w * h * 4), s = a.d, r = a.w * 4;
    for (let y = 0, q = 0; y < h; y++) for (let x = 0, p = 2 * y * r; x < w; x++, p += 8, q += 4) {
      d[q] = (s[p] + s[p + 4] + s[p + r] + s[p + r + 4] + 2) >> 2;
      d[q + 1] = (s[p + 1] + s[p + 5] + s[p + r + 1] + s[p + r + 5] + 2) >> 2;
      d[q + 2] = (s[p + 2] + s[p + 6] + s[p + r + 2] + s[p + r + 6] + 2) >> 2;
    }
    out.push({ w, h, d });
  }
  return out;
}

/** Homography that takes the unit square to the four corners q = [[x, y] top left, top right, bottom right, bottom left]. */
export function fromUnit(q) {
  const [[x0, y0], [x1, y1], [x2, y2], [x3, y3]] = q, sx = x0 - x1 + x2 - x3, sy = y0 - y1 + y2 - y3, dx1 = x1 - x2, dx2 = x3 - x2, dy1 = y1 - y2, dy2 = y3 - y2;
  const D = dx1 * dy2 - dx2 * dy1, g = (sx * dy2 - dx2 * sy) / D, h = (dx1 * sy - sx * dy1) / D;
  return [x1 - x0 + g * x1, x3 - x0 + h * x3, x0, y1 - y0 + g * y1, y3 - y0 + h * y3, y0, g, h, 1];
}

export function through(M, u, v) {
  const z = M[6] * u + M[7] * v + 1;
  return [(M[0] * u + M[1] * v + M[2]) / z, (M[3] * u + M[4] * v + M[5]) / z];
}

/**
 * Cuts w x h pixels out of the photo. (u0, v0) to (u1, v1) is the wanted part in shares of the card, (0, 0) to (1, 1) being the whole card.
 * Returns red, green and blue as three Float32Array planes, or one grey plane.
 */
export function cut(pics, q, w, h, [u0, v0, u1, v1] = [0, 0, 1, 1], grey = false) {
  const M = fromUnit(q), a = through(M, u0, (v0 + v1) / 2), b = through(M, u1, (v0 + v1) / 2), step = Math.hypot(b[0] - a[0], b[1] - a[1]) / w;
  const n = Math.min(pics.length - 1, Math.max(0, Math.round(Math.log2(Math.max(step, 1))))), { w: W, h: H, d } = pics[n], k = 1 / (1 << n), N = w * h, out = new Float32Array(grey ? N : 3 * N);
  for (let y = 0, o = 0; y < h; y++) {
    const v = v0 + (v1 - v0) * (y + 0.5) / h;
    for (let x = 0; x < w; x++, o++) {
      const u = u0 + (u1 - u0) * (x + 0.5) / w, z = 1 / (M[6] * u + M[7] * v + 1);
      let X = (M[0] * u + M[1] * v + M[2]) * z * k - 0.5, Y = (M[3] * u + M[4] * v + M[5]) * z * k - 0.5;
      X = X < 0 ? 0 : X > W - 1 ? W - 1 : X; Y = Y < 0 ? 0 : Y > H - 1 ? H - 1 : Y;
      const i = X | 0, j = Y | 0, fx = X - i, fy = Y - j, p = (j * W + i) * 4, r = i + 1 < W ? 4 : 0, s = j + 1 < H ? W * 4 : 0;
      const e = (1 - fx) * (1 - fy), f = fx * (1 - fy), g = (1 - fx) * fy, m = fx * fy;
      const R = d[p] * e + d[p + r] * f + d[p + s] * g + d[p + r + s] * m, G = d[p + 1] * e + d[p + r + 1] * f + d[p + s + 1] * g + d[p + r + s + 1] * m, B = d[p + 2] * e + d[p + r + 2] * f + d[p + s + 2] * g + d[p + r + s + 2] * m;
      if (grey) out[o] = 0.299 * R + 0.587 * G + 0.114 * B;
      else { out[o] = R; out[o + N] = G; out[o + 2 * N] = B; }
    }
  }
  return out;
}

/** Mean over a (2r + 1) square, with the edge pixels repeated beyond the edge. */
function box(a, w, h, r) {
  const n = 2 * r + 1, t = new Float32Array(w * h), out = new Float32Array(w * h);
  for (let y = 0; y < h; y++) {
    const o = y * w;
    let s = a[o] * r;
    for (let x = 0; x <= r; x++) s += a[o + Math.min(x, w - 1)];
    for (let x = 0; x < w; x++) { t[o + x] = s / n; s += a[o + Math.min(x + r + 1, w - 1)] - a[o + Math.max(x - r, 0)]; }
  }
  for (let x = 0; x < w; x++) {
    let s = t[x] * r;
    for (let y = 0; y <= r; y++) s += t[Math.min(y, h - 1) * w + x];
    for (let y = 0; y < h; y++) { out[y * w + x] = s / n; s += t[Math.min(y + r + 1, h - 1) * w + x] - t[Math.max(y - r, 0) * w + x]; }
  }
  return out;
}

const within = (v) => (v < -2.5 ? -2.5 : v > 2.5 ? 2.5 : v);

/**
 * 720 numbers that describe a card's picture, whatever the light: 560 for light and dark (each pixel against its
 * surroundings) and 160 for colour (each patch against the whole card). The card is 80 x 112 pixels, c as cut() gives it.
 */
export function describePicture(c) {
  const w = 80, h = 112, N = w * h, Y = new Float32Array(N), Y2 = new Float32Array(N), out = new Float32Array(720);
  for (let i = 0; i < N; i++) { const y = 0.299 * c[i] + 0.587 * c[i + N] + 0.114 * c[i + 2 * N]; Y[i] = y; Y2[i] = y * y; }
  const mean = box(Y, w, h, 14), square = box(Y2, w, h, 14);
  for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) {
    const i = y * w + x, spread = Math.sqrt(Math.max(square[i] - mean[i] * mean[i], 0)) + 8;
    out[(y >> 2) * 20 + (x >> 2)] += within((Y[i] - mean[i]) / spread) / 16;
  }
  const lum = new Float32Array(80), red = new Float32Array(80), blue = new Float32Array(80);
  for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) {
    const i = y * w + x, k = Math.floor(y / 14) * 10 + (x >> 3);
    lum[k] += Y[i] / 112; red[k] += (c[i] - Y[i]) / 112; blue[k] += (c[i + 2 * N] - Y[i]) / 112;
  }
  let mr = 0, mb = 0;
  for (let k = 0; k < 80; k++) { red[k] /= lum[k] + 24; blue[k] /= lum[k] + 24; mr += red[k] / 80; mb += blue[k] / 80; }
  for (let k = 0; k < 80; k++) { out[560 + k] = within((red[k] - mr) * 4); out[640 + k] = within((blue[k] - mb) * 4); }
  return out;
}

/** The 64 numbers a picture is looked up by. prints: {mean, project} from the fingerprint file. colour: how much the colours count. */
export function fingerprint(c, prints, colour = 1) {
  const raw = describePicture(c), f = new Float32Array(64), P = prints.project;
  for (let i = 0; i < 720; i++) { const v = (raw[i] - prints.mean[i]) * (i < 560 ? 1 : colour), at = i * 64; for (let k = 0; k < 64; k++) f[k] += v * P[at + k]; }
  let n = 0;
  for (const v of f) n += v * v;
  n = Math.sqrt(n);
  return f.map((v) => v / n);
}
