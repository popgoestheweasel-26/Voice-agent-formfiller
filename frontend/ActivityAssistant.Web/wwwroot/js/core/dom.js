/** Small DOM helpers used by the screens (no framework). */

export const $ = (selector, root = document) => root.querySelector(selector);
export const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];

const ESC = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
export function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (c) => ESC[c]);
}

/**
 * Creates an element: h("button", { class: "btn", type: "button", onclick: fn, "aria-label": "Close" }, "Text", child)
 * - `class` / `className`: class names; `style`: an object or a string; `dataset`: an object
 * - `on<event>`: an event listener; `hidden`, `disabled`, `checked`...: booleans
 * - children: strings (as text, never HTML), nodes, arrays, or null/false (skipped)
 */
export function h(tag, props = {}, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(props ?? {})) {
    if (value === undefined || value === null || value === false) continue;
    if (key === "class" || key === "className") el.className = value;
    else if (key === "style" && typeof value === "object") Object.assign(el.style, value);
    else if (key === "dataset") Object.assign(el.dataset, value);
    else if (key.startsWith("on") && typeof value === "function") el.addEventListener(key.slice(2).toLowerCase(), value);
    else if (key === "value" && "value" in el) el.value = value;
    else if (value === true) el.setAttribute(key, "");
    else el.setAttribute(key, String(value));
  }
  append(el, children);
  return el;
}

function append(el, children) {
  for (const c of children) {
    if (c === null || c === undefined || c === false || c === true) continue;
    if (Array.isArray(c)) append(el, c);
    else el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
}

/** A Bootstrap icon: icon("mic") gives <i class="bi bi-mic">. */
export function icon(name, cls = "") {
  return h("i", { class: `bi bi-${name}${cls ? ` ${cls}` : ""}`, "aria-hidden": "true" });
}

/** Replaces the children of `el`. */
export function render(el, ...children) {
  el.replaceChildren();
  append(el, children);
  return el;
}

/** Shows or hides an element (the `hidden` attribute). */
export function show(el, visible) {
  if (el) el.hidden = !visible;
}
