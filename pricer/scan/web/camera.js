// The live camera. It needs a secure address, which the PC's own (localhost) is and the phone's over Wi-Fi is not; there
// the phone's camera app takes the pictures, and better ones.

import { h, svg } from "./dom.js";

const PAUSE = 120;                                                        // milliseconds between two looks

export class Camera {
  /** tools: ask, take(cards, picture, ms), small(bitmap), closed(). */
  constructor(stage, tools) {
    Object.assign(this, { stage, on: false, byItself: true, ...tools });
  }

  async start() {
    try {
      this.stream = await navigator.mediaDevices.getUserMedia({ audio: false, video: { facingMode: "environment", width: { ideal: 3840 }, height: { ideal: 2160 } } });
    } catch (e) {
      throw new Error(e.name === "NotAllowedError" ? "The browser may not use the camera. Allow it in the address bar and try again." : "The camera did not start. Is another program using it?");
    }
    this.on = true;
    this.video = h("video", { srcObject: this.stream, muted: true, playsInline: true, "aria-label": "Live picture from the camera" });
    this.marks = svg("svg", { class: "marks" });
    const self = h("input", { type: "checkbox", checked: this.byItself, onchange: () => { this.byItself = self.checked; } });
    this.stage.replaceChildren(h("div.live", {}, this.video, this.marks), h("div.bar", {}, h("label.check", {}, self, "Add each card by itself"), h("button", { onclick: () => this.stop() }, "Close camera")));
    await this.video.play();
    this.watch();
  }

  stop() {
    this.on = false;
    for (const t of this.stream.getTracks()) t.stop();
    this.closed();
  }

  /** Looks at the picture a few times a second. A card seen the same way twice is added once; it can come again after it has left. */
  async watch() {
    let last = "", added = "";
    while (this.on) {
      const frame = await createImageBitmap(this.video).catch(() => null);
      if (!frame) { await new Promise((r) => setTimeout(r, PAUSE)); continue; }
      const copy = await createImageBitmap(frame), t = performance.now(), { cards, w, h: high } = await this.ask("scan", { bitmap: frame, quick: true }, null, [frame]);
      if (!this.on) return;
      this.draw(cards, w, high);
      const known = cards.filter((c) => c.state !== "unknown"), key = known.map((c) => c.options[0].name).sort().join("\n");
      if (!known.length) added = "";
      if (this.byItself && key && key === last && key !== added && known.length === cards.length) {
        added = key;
        this.take(cards, await this.small(copy), performance.now() - t);
      }
      last = key;
      copy.close();
      await new Promise((r) => setTimeout(r, PAUSE));
    }
  }

  draw(cards, w, high) {
    this.marks.setAttribute("viewBox", `0 0 ${w} ${high}`);
    this.marks.replaceChildren(...cards.map((c) => svg("polygon", { class: c.state, points: c.q.map(([x, y]) => `${x * w},${y * high}`).join(" ") })));
  }

  /** One photo now, looked at closely. */
  async shoot() {
    const frame = await createImageBitmap(this.video), picture = await this.small(frame), t = performance.now();
    this.stage.classList.add("shot");
    setTimeout(() => this.stage.classList.remove("shot"), 180);
    const { cards } = await this.ask("scan", { bitmap: frame }, null, [frame]);
    this.take(cards, picture, performance.now() - t);
  }
}
