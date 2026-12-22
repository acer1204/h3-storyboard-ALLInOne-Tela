// Toasts, dialogs, menus. One stack of layers: Escape and the backdrop close only the top one,
// focus stays inside a dialog and goes back to the control that opened it.
import { h } from "./dom.js";
import { icon } from "./icons.js";
import { t } from "./i18n.js";

const layers = [];
let serial = 0;

const FOCUSABLE = "a[href],button:not([disabled]),input:not([disabled]):not([type=hidden]),select:not([disabled]),textarea:not([disabled]),summary,[contenteditable=true],[tabindex]:not([tabindex='-1'])";
const focusables = (root) => [...root.querySelectorAll(FOCUSABLE)].filter((el) => el.getClientRects().length > 0);

/** Number of open layers; the shell ignores its shortcuts while a dialog is open. */
export const layerCount = () => layers.filter((l) => l.modal).length;

function push(layer) {
  layer.opener = document.activeElement;
  layers.push(layer);
  layer.el.style.zIndex = String(100 + layers.length * 2);
  document.body.append(layer.el);
  document.documentElement.classList.toggle("locked", layerCount() > 0);
}

function drop(layer) {
  const i = layers.indexOf(layer);
  if (i < 0) return;
  for (const above of layers.slice(i + 1).reverse()) above.close();      // a menu over a dialog goes with it
  layers.splice(layers.indexOf(layer), 1);
  const inside = layer.el.contains(document.activeElement) || document.activeElement === document.body;
  layer.el.remove();
  document.documentElement.classList.toggle("locked", layerCount() > 0);
  if (inside && layer.opener?.isConnected && layer.opener !== document.body) layer.opener.focus({ preventScroll: true });
}

document.addEventListener("keydown", (e) => {
  const top = layers[layers.length - 1];
  if (!top) return;
  if (e.key === "Escape" && !e.isComposing) {
    if (document.fullscreenElement) return;
    e.preventDefault();
    e.stopPropagation();
    top.close();
  } else if (e.key === "Tab" && top.modal) {
    const list = focusables(top.el);
    if (!list.length) { e.preventDefault(); return; }
    const at = list.indexOf(document.activeElement);
    if (e.shiftKey ? at <= 0 : at === list.length - 1 || at < 0) {
      e.preventDefault();
      list[e.shiftKey ? list.length - 1 : 0].focus();
    }
  }
}, true);

document.addEventListener("focusin", (e) => {
  const top = layers[layers.length - 1];
  if (top?.modal && !top.el.contains(e.target) && !e.target.closest?.("#toasts")) {
    (focusables(top.el)[0] || top.el).focus({ preventScroll: true });
  }
});

// ---------------------------------------------------------------- toast

const TOAST_ICON = { info: "info", ok: "check", warn: "warn", error: "error" };

/** Toasts sit above the sending bar wherever it is and however high it has grown. */
function lift() {
  const region = document.getElementById("toasts");
  if (!region?.children.length) return;
  region.style.bottom = "";
  const own = region.getBoundingClientRect();
  const bar = [...document.querySelectorAll(".g-bar,.fm-bar")].find((x) => x.offsetHeight)?.getBoundingClientRect();
  if (bar && bar.top < own.bottom + 8 && bar.bottom > own.top) region.style.bottom = `${window.innerHeight - bar.top + 10}px`;
}
const grown = new ResizeObserver(lift);
let follow = 0;
window.addEventListener("scroll", lift, { passive: true });
window.addEventListener("resize", lift);

/**
 * toast("已儲存", {kind: "ok"}); action {label, run}. The same text is shown once.
 * ms 0 = stays until closed; default 4 s, 8 s for errors and toasts with an action.
 */
export function toast(text, { kind = "info", ms, action } = {}) {
  let region = document.getElementById("toasts");
  if (!region) {
    region = h("div", { id: "toasts", role: "status", "aria-live": "polite" });
    document.body.append(region);
  }
  const message = String(text ?? "");
  for (const old of [...region.children]) if (old.dataset.text === `${kind}:${message}`) old.remove();
  while (region.children.length >= 4) region.firstChild.remove();
  let timer = 0;
  const life = ms ?? (kind === "error" || action ? 8000 : 4000);
  const close = () => { clearTimeout(timer); el.remove(); };
  const el = h("div", { class: `toast t-${kind}`, "data-text": `${kind}:${message}`, role: kind === "error" ? "alert" : null },
    icon(TOAST_ICON[kind] || "info"),
    h("span", { class: "toast-text" }, message),
    action && h("button", { class: "btn ghost mini", type: "button", onclick: () => { close(); action.run?.(); } }, action.label),
    h("button", { class: "iconbtn", type: "button", "aria-label": t("shell.close"), onclick: close }, icon("close", 14)));
  const arm = () => { clearTimeout(timer); if (life) timer = setTimeout(close, life); };
  el.addEventListener("pointerenter", () => clearTimeout(timer));
  el.addEventListener("pointerleave", arm);
  region.append(el);
  for (const x of document.querySelectorAll("body,.g-bar,.fm-bar")) grown.observe(x);          // body: the next view may bring its own bar
  // what loads above a bar moves it without changing any of these sizes
  follow ||= setInterval(() => { if (region.children.length) lift(); else { clearInterval(follow); follow = 0; } }, 250);
  lift();
  arm();
  return { el, close };
}

// ---------------------------------------------------------------- dialogs

const kindClass = (kind) => (kind === "ghost" ? "btn ghost" : kind === "danger" ? "btn danger" : "btn");

function bodyNode(body) {
  if (body === null || body === undefined || body === "") return null;
  return body instanceof Node ? body : h("p", { class: "sheet-text" }, body);
}

function modal({ title, content, foot, wide, onClose, label }) {
  const id = `dlg${++serial}`;
  const head = h("div", { class: "sheet-head" },
    h("h2", { id, class: "sheet-title" }, title || ""),
    h("button", { class: "iconbtn", type: "button", "aria-label": t("shell.close"), onclick: () => layer.close() }, icon("close", 16)));
  const box = h("div", { class: `sheet${wide ? " wide" : ""}`, role: "dialog", "aria-modal": "true", tabindex: -1,
    "aria-labelledby": title ? id : null, "aria-label": title ? null : label || "" },
  head, h("div", { class: "sheet-body" }, content), foot && h("div", { class: "sheet-foot" }, foot));
  const el = h("div", { class: "modal on" }, box);
  let downOutside = false;                                   // a text selection that ends outside must not close
  el.addEventListener("pointerdown", (e) => { downOutside = e.target === el; });
  el.addEventListener("click", (e) => { if (e.target === el && downOutside) layer.close(); });
  let open = true;
  const layer = {
    el, modal: true,
    close: (result = null) => {
      if (!open) return;
      open = false;
      drop(layer);
      onClose?.(result);
    },
  };
  push(layer);
  return { el: box, layer };
}

/**
 * Small question. Resolves to {id, value} of the pressed button, or null for Escape, the backdrop,
 * the close sign and any button with the id "cancel".
 * buttons default: cancel + ok. input: {value, placeholder, must, label, multiline, type}; must = text that
 * has to be typed, or true = not empty; it locks every button that is not "ghost".
 */
export function ask({ title, body, buttons, input } = {}) {
  return new Promise((resolve) => {
    const list = buttons || [
      { id: "cancel", label: t("shell.cancel"), kind: "ghost" },
      { id: "ok", label: t("shell.ok"), kind: "primary" }];
    let field = null;
    if (input) {
      field = input.multiline
        ? h("textarea", { class: "area", rows: 4, value: input.value ?? "", placeholder: input.placeholder })
        : h("input", { class: "inp", type: input.type || "text", value: input.value ?? "", placeholder: input.placeholder, autocomplete: "off" });
    }
    const fits = () => !input?.must || (input.must === true ? field.value.trim() !== "" : field.value.trim() === input.must);
    const nodes = list.map((b) => h("button", {
      class: kindClass(b.kind), type: "button", disabled: b.disabled || false, title: b.why,
      onclick: () => finish(b.id === "cancel" ? null : { id: b.id, value: field ? field.value : undefined }),
    }, b.label));
    const lock = () => list.forEach((b, i) => { nodes[i].disabled = !!b.disabled || (b.kind !== "ghost" && !fits()); });
    const finish = (result) => layer.close(result);
    const { el, layer } = modal({
      title,
      content: [bodyNode(body), field && h("div", { class: "fld" }, input.label && h("span", { class: "flabel" }, input.label), field)],
      foot: nodes,
      onClose: resolve,
    });
    el.classList.add("small");
    if (field) {
      lock();
      field.addEventListener("input", lock);
      field.addEventListener("keydown", (e) => {
        if (e.key !== "Enter" || e.isComposing || (input.multiline && !e.ctrlKey)) return;
        e.preventDefault();
        const main = [...list.keys()].reverse().find((i) => list[i].kind !== "ghost" && !nodes[i].disabled);
        if (main !== undefined) nodes[main].click();
      });
      field.focus();
      field.select?.();
    } else {
      // a destructive answer never has the focus at the start
      const at = list.findIndex((b) => b.kind !== "ghost" && b.kind !== "danger" && !b.disabled);
      (nodes[at] || nodes.find((n) => !n.disabled) || el).focus();
    }
  });
}

/**
 * Larger dialog with own content. buttons: {id, label, kind, disabled, run(close)}; without run the button
 * closes. run may return a promise (button is busy meanwhile); a result of false keeps the dialog open.
 * onClose(id) gets the id of the button, or null.
 */
export function sheet({ title, body, buttons, wide, onClose } = {}) {
  const nodes = (buttons || []).map((b) => {
    const btn = h("button", { class: kindClass(b.kind), type: "button", disabled: b.disabled || false, title: b.why, "data-id": b.id }, b.label);
    btn.addEventListener("click", async () => {
      if (!b.run) { layer.close(b.id); return; }
      try {
        const r = b.run(() => layer.close(b.id));
        const value = r && typeof r.then === "function" ? await busy(btn, r) : r;
        if (value !== false) layer.close(b.id);
      } catch (err) { toast(err.message || String(err), { kind: "error" }); }
    });
    return btn;
  });
  const { el, layer } = modal({ title, content: bodyNode(body), foot: nodes.length ? nodes : null, wide, onClose });
  const first = el.querySelector("[autofocus]") || focusables(el.querySelector(".sheet-body"))[0];
  (first || el).focus({ preventScroll: true });
  return { el, close: (id = null) => layer.close(id) };
}

// ---------------------------------------------------------------- menu and popover

function place(el, anchor) {
  const point = anchor instanceof Element ? null : anchor;
  const r = point ? { left: point.x ?? point.clientX ?? 0, right: point.x ?? point.clientX ?? 0, top: point.y ?? point.clientY ?? 0, bottom: point.y ?? point.clientY ?? 0 }
    : anchor.getBoundingClientRect();
  const w = el.offsetWidth, hgt = el.offsetHeight, gap = point ? 2 : 6, edge = 8;
  const vw = document.documentElement.clientWidth, vh = window.innerHeight;
  let x = r.left, y = r.bottom + gap;
  if (x + w > vw - edge) x = Math.max(edge, (point ? r.left : r.right) - w);
  if (y + hgt > vh - edge) y = r.top - gap - hgt >= edge ? r.top - gap - hgt : Math.max(edge, vh - edge - hgt);
  el.style.left = `${Math.max(edge, x)}px`;
  el.style.top = `${y}px`;
}

function floating(el, anchor, onClose) {
  let open = true;
  const outside = (e) => {
    if (el.contains(e.target)) return;
    const i = layers.indexOf(layer);
    if (layers.slice(i + 1).some((l) => l.el.contains(e.target))) return;
    if (anchor instanceof Element && anchor.contains(e.target)) {
      const swallow = (c) => { c.preventDefault(); c.stopPropagation(); };         // second press on the button closes
      anchor.addEventListener("click", swallow, { capture: true, once: true });
      setTimeout(() => anchor.removeEventListener("click", swallow, { capture: true }), 600);
    }
    layer.close();
  };
  const move = () => { if (!(anchor instanceof Element)) return; if (anchor.isConnected) place(el, anchor); else layer.close(); };
  const layer = {
    el, modal: false,
    close: () => {
      if (!open) return;
      open = false;
      document.removeEventListener("pointerdown", outside, true);
      window.removeEventListener("resize", move);
      window.removeEventListener("scroll", move, true);
      if (anchor instanceof Element) anchor.removeAttribute("aria-expanded");
      drop(layer);
      onClose?.();
    },
  };
  push(layer);
  if (anchor instanceof Element) anchor.setAttribute("aria-expanded", "true");
  place(el, anchor);
  document.addEventListener("pointerdown", outside, true);
  window.addEventListener("resize", move);
  window.addEventListener("scroll", move, true);
  return layer;
}

/**
 * menu(button or {x, y}, items). An item: {id, label, icon, disabled, why, run, danger, on}; null = line.
 * why is shown below a disabled entry. Returns close().
 */
export function menu(anchor, items) {
  const el = h("div", { class: "menu", role: "menu", tabindex: -1 });
  let layer = null;
  for (const item of items) {
    if (!item) { if (el.childElementCount) el.append(h("hr")); continue; }
    el.append(h("button", {
      type: "button", role: "menuitem", class: [item.danger && "danger", item.on && "on"],
      "aria-disabled": item.disabled ? "true" : null,
      onclick: (e) => {
        if (item.disabled) { e.preventDefault(); return; }
        layer.close();
        item.run?.();
      },
    }, item.icon ? icon(item.icon, 16) : h("span", { class: "ico" }),
    h("span", null, item.label, item.why && item.disabled ? h("small", null, item.why) : null)));
  }
  layer = floating(el, anchor);
  const list = [...el.querySelectorAll("button")];
  el.addEventListener("keydown", (e) => {
    const at = list.indexOf(document.activeElement);
    const to = { ArrowDown: at + 1, ArrowUp: at < 0 ? list.length - 1 : at - 1, Home: 0, End: list.length - 1 }[e.key];
    if (e.key === "Tab") { e.preventDefault(); layer.close(); return; }
    if (to === undefined) return;
    e.preventDefault();
    list[(to + list.length) % list.length]?.focus();
  });
  (list[0] || el).focus({ preventScroll: true });
  return layer.close;
}

/** Shows a node next to anchor; closes by Escape or a press outside. Returns close(). onClose is optional. */
export function popover(anchor, node, onClose) {
  const el = h("div", { class: "popover", tabindex: -1 }, node);
  const layer = floating(el, anchor, onClose);
  (el.querySelector("[autofocus]") || focusables(el)[0] || el).focus({ preventScroll: true });
  return layer.close;
}

// ---------------------------------------------------------------- small helpers

/** Copies text; also over plain http from another device, where navigator.clipboard does not exist. */
export async function copy(text) {
  const value = String(text ?? "");
  if (window.isSecureContext && navigator.clipboard) {
    try { await navigator.clipboard.writeText(value); return true; } catch { /* use the old way */ }
  }
  const before = document.activeElement;
  const area = h("textarea", { class: "sr-only", value, readonly: true, "aria-hidden": "true" });
  (layers[layers.length - 1]?.el || document.body).append(area);
  area.focus({ preventScroll: true });
  area.select();
  area.setSelectionRange(0, value.length);
  let ok = false;
  try { ok = document.execCommand("copy"); } catch { ok = false; }
  area.remove();
  before?.focus?.({ preventScroll: true });
  return ok;
}

/** Locks the button and shows a spinner until the promise ends; gives the promise back. */
export async function busy(button, promise) {
  const was = button ? button.disabled : false;
  if (button) { button.disabled = true; button.classList.add("busy"); button.setAttribute("aria-busy", "true"); }
  try {
    return await (typeof promise === "function" ? promise() : promise);
  } finally {
    if (button) { button.disabled = was; button.classList.remove("busy"); button.removeAttribute("aria-busy"); }
  }
}

/**
 * Touch and pen: hold 500 ms, then fn({x, y, clientX, clientY, target}); the click after it is swallowed.
 * The point can go straight into menu(). The mouse uses "contextmenu", which stays with the caller.
 */
export function longPress(el, fn) {
  let timer = 0, x = 0, y = 0, fired = false;
  const stop = () => { clearTimeout(timer); timer = 0; };
  const down = (e) => {
    fired = false;
    if (e.pointerType === "mouse" || !e.isPrimary) return;
    ({ clientX: x, clientY: y } = e);
    const { target } = e;
    stop();
    timer = setTimeout(() => { timer = 0; fired = true; fn({ x, y, clientX: x, clientY: y, target }); }, 500);
  };
  const move = (e) => { if (timer && Math.hypot(e.clientX - x, e.clientY - y) > 10) stop(); };
  const click = (e) => { if (fired) { fired = false; e.preventDefault(); e.stopPropagation(); } };
  const ctx = (e) => { if (timer || fired) { e.preventDefault(); e.stopImmediatePropagation(); } };
  el.addEventListener("pointerdown", down);
  el.addEventListener("pointermove", move);
  el.addEventListener("pointerup", stop);
  el.addEventListener("pointercancel", stop);
  el.addEventListener("click", click, true);
  el.addEventListener("contextmenu", ctx, true);
  return () => {
    stop();
    for (const [n, f, c] of [["pointerdown", down], ["pointermove", move], ["pointerup", stop], ["pointercancel", stop], ["click", click, true], ["contextmenu", ctx, true]]) el.removeEventListener(n, f, c);
  };
}

/** Designed empty, loading and error states: emptyState({icon, title, text, action:{label, run}, kind}). */
export function emptyState({ icon: name = "info", title, text, action, kind } = {}) {
  return h("div", { class: `empty${kind === "error" ? " bad" : ""}`, role: kind === "error" ? "alert" : null },
    kind === "loading" ? h("span", { class: "spin" }) : icon(kind === "error" ? "error" : name, 28),
    title && h("b", null, title),
    text && h("span", null, text),
    action && h("button", { class: "btn ghost mini", type: "button", onclick: action.run }, action.label));
}
