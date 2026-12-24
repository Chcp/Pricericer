// Small helpers for building the page. Text always goes in as text, never as HTML.

export const $ = (id) => document.getElementById(id);

/** An element: h("button.main", {onclick, "aria-label": "…"}, "Text", child). A missing child (null, false, "") is left out. */
export function h(what, props = {}, ...children) {
  const [tag, ...classes] = what.split("."), e = document.createElement(tag);
  if (classes.length) e.className = classes.join(" ");
  for (const [k, v] of Object.entries(props)) {
    if (v === null || v === undefined || v === false) continue;
    if (k.startsWith("on")) e.addEventListener(k.slice(2), v); else if (k in e && !k.includes("-") && k !== "list") e[k] = v; else e.setAttribute(k, v);
  }
  e.append(...children.flat().filter((c) => c || c === 0));
  return e;
}

/** An SVG element, or one of the page's own marks: icon("tick"). */
export function svg(tag, props = {}, ...children) {
  const e = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(props)) if (k.startsWith("on")) e.addEventListener(k.slice(2), v); else e.setAttribute(k, v);
  e.append(...children);
  return e;
}
export const icon = (name) => svg("svg", { class: `icon ${name}`, "aria-hidden": "true" }, svg("use", { href: `#${name}` }));

/** Says something to screen readers without showing it. */
export function say(text) { $("say").textContent = text; }

let hide = 0;
/** A short note at the foot of the page, with at most one button. */
export function note(text, button = null, act = null) {
  const box = $("note");
  clearTimeout(hide);
  box.replaceChildren(h("span", {}, text), button ? h("button", { onclick: () => { box.hidden = true; act(); } }, button) : "");
  box.hidden = false;
  hide = setTimeout(() => { box.hidden = true; }, button ? 9000 : 5000);
}

/** A minus, a number and a plus. */
export function stepper(label, value, change, least = 1) {
  const n = h("output", {}, value), by = (d) => { value = Math.min(999, Math.max(least, value + d)); n.textContent = value; change(value); };
  return h("span.stepper", { role: "group", "aria-label": label }, h("button", { type: "button", "aria-label": "One fewer", onclick: () => by(-1) }, "\u2212"), n, h("button", { type: "button", "aria-label": "One more", onclick: () => by(1) }, "+"));
}

/** A row of choices of which one is on. choices: [[value, text, note]]. */
export function choices(label, list, value, change) {
  return h("div.choices", { role: "radiogroup", "aria-label": label }, list.map(([v, text, more]) => h("button", {
    type: "button", role: "radio", "aria-checked": String(v === value), onclick: () => change(v) }, text, more ? h("small", {}, more) : null)));
}
