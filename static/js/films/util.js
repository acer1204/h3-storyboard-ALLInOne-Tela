// Small helpers shared by the long film views (md, story, rfilm, packs).
import { t } from "../core/i18n.js";
import { h } from "../core/dom.js";
import { icon } from "./icons.js";
import { fileUrl, thumbUrl } from "../core/api.js";

/** h() of the core with three shorthands: text, on:{event: fn}, data:{name: value}. */
export function E(tag, props, ...kids) {
  const { on, data, text, ...rest } = props || {};
  for (const [k, v] of Object.entries(data || {})) rest["data-" + k] = v;
  const el = h(tag, rest, text, ...kids);
  for (const [ev, fn] of Object.entries(on || {})) el.addEventListener(ev, fn);
  return el;
}

export function put(el, ...kids) {
  el.replaceChildren(...kids.flat(4).filter((k) => k !== null && k !== undefined && k !== false));
  return el;
}

/** Runs a redraw and puts the focus back on the same control of the same row (rows carry data-row). */
export function keepFocus(root, redraw) {
  const at = root.contains(document.activeElement) ? document.activeElement : null, row = at && at.closest("[data-row]");
  const all = (el) => [el, ...el.querySelectorAll("button,input,select,textarea,summary")];
  const path = (el) => { const out = []; for (let x = el; x && x !== root; x = x.parentElement) if (x.dataset.row) out.push(x.dataset.row); return out.join("/"); };
  const id = row && path(row), i = row ? all(row).indexOf(at) : -1;
  redraw();
  if (i < 0) return;
  const next = [...root.querySelectorAll("[data-row]")].find((x) => path(x) === id), to = next && all(next)[i];
  if (to) { if (!to.disabled) to.focus({ preventScroll: true }); else { const other = all(next).slice(1).find((x) => !x.disabled); if (other) other.focus({ preventScroll: true }); } }
}

/** Collects clean-up work of a view or a part. */
export function scope() {
  const list = [];
  return {
    add(fn) { if (typeof fn === "function") list.push(fn); else if (fn && typeof fn.unmount === "function") list.push(() => fn.unmount()); return fn; },
    listen(target, type, fn, opt) { target.addEventListener(type, fn, opt); list.push(() => target.removeEventListener(type, fn, opt)); },
    end() { while (list.length) { try { list.pop()(); } catch (e) { console.warn(e); } } },
  };
}

export const clone = (x) => (x === undefined ? undefined : JSON.parse(JSON.stringify(x)));
export const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

/** Seconds to the md clock mm:ss.mmm (hours only when needed). */
export function clock(sec, digits = 3) {
  const unit = 10 ** digits;
  const n = Math.max(0, Math.round((Number(sec) || 0) * unit));
  const s = n / unit, h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60);
  const rest = (n - (h * 3600 + m * 60) * unit) / unit;
  const two = (v) => String(v).padStart(2, "0");
  const tail = rest.toFixed(digits).padStart(digits ? digits + 3 : 2, "0");
  return (h ? two(h) + ":" : "") + two(m) + ":" + tail;
}

/** "83", "1:23.4", "00:01:23.4" to seconds; null when it is no time. */
export function parseClock(text) {
  const parts = String(text ?? "").trim().replace(/：/g, ":").replace(/，/g, ".").split(":");
  if (!parts[0] && parts.length === 1) return null;
  if (parts.length > 3 || !parts.every((p, i) => (i === parts.length - 1 ? /^\d+(\.\d+)?$/ : /^\d+$/).test(p.trim()))) return null;
  return Math.round(parts.reduce((a, p) => a * 60 + Number(p), 0) * 1000) / 1000;
}

export const secs = (x) => t("films.sec", { n: String(Math.round((Number(x) || 0) * 100) / 100) });

let seq = 0;
/** One form field in the shared markup. */
export function fld(label, control, { field, hint, cls } = {}) {
  let input = control;
  if (control instanceof Element && !control.matches("input,select,textarea")) input = control.querySelector("input,select,textarea");
  const lab = E("span", { class: "flabel", text: label });
  const target = input && !input.getAttribute("aria-label") && !input.getAttribute("aria-labelledby") ? input : control;
  if (target instanceof Element && !target.getAttribute("aria-label") && !target.getAttribute("aria-labelledby")) {
    lab.id = `fm-l${++seq}`;
    target.setAttribute("aria-labelledby", lab.id);
    if (target !== input && !target.getAttribute("role")) target.setAttribute("role", "group");
  }
  return E("div", { class: "fld" + (cls ? " " + cls : ""), "data-field": field }, lab, control, hint ? E("p", { class: "hint", text: hint }) : null);
}

export function select(options, value, onChange, props) {
  const el = E("select", { class: "inp", on: { change: () => onChange(el.value) }, ...props },
    options.map(([v, label, why]) => E("option", { value: v, disabled: !!why, title: why }, label + (why ? `（${why}）` : ""))));
  if (value !== undefined && value !== null && !options.some(([v]) => String(v) === String(value))) el.append(E("option", { value }, String(value)));
  el.value = value ?? "";
  return el;
}

/** Segmented control. set(value) shows another value without a callback. */
export function seg(options, value, onChange, { label, small = true } = {}) {
  const el = E("div", { class: "seg fm-seg" + (small ? " sm" : ""), role: "radiogroup", "aria-label": label });
  let now = value;
  const buttons = options.map(([v, text, title]) => {
    const b = E("button", { type: "button", role: "radio", title, on: { click: () => { if (now !== v) { set(v); onChange(v); } } } }, text);
    b._v = v;
    el.append(b);
    return b;
  });
  el.addEventListener("keydown", (ev) => {
    const d = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[ev.key];
    if (!d) return;
    ev.preventDefault();
    const i = buttons.findIndex((b) => b._v === now);
    const b = buttons[(i + d + buttons.length) % buttons.length];
    b.focus(); b.click();
  });
  function set(v) {
    now = v;
    const known = buttons.some((b) => b._v === v);
    buttons.forEach((b, i) => { const on = b._v === v; b.classList.toggle("on", on); b.setAttribute("aria-checked", String(on)); b.tabIndex = on || (!known && i === 0) ? 0 : -1; });
  }
  set(value);
  return { el, set };
}

/** Same as tick, drawn as the switch the generate page uses for its settings. */
export function toggle(label, checked, onChange, props) {
  const el = tick(label, checked, onChange, props);
  el.className = "switch";
  return el;
}

export function tick(label, checked, onChange, props) {
  const box = E("input", { type: "checkbox", checked, on: { change: () => onChange(box.checked) } });
  const el = E("label", { class: "fm-tick", ...props }, box, E("span", null, label));
  el.box = box;
  return el;
}

export function btn(label, run, { kind = "ghost mini", ic, title, disabled, aria, cls } = {}) {
  return E("button", { type: "button", class: `btn ${kind}` + (cls ? " " + cls : ""), title, disabled, "aria-label": aria || (label ? undefined : title), on: { click: run } },
    ic ? icon(ic, 15) : null, label ? E("span", { text: label }) : null);
}

export const badge = (text, tone = "mut", title) => E("span", { class: `badge b-${tone}`, text, title });
export const hint = (text, cls = "") => E("p", { class: "hint " + cls, text });

/** Picture of a FileRef; image cards and video covers both go through the thumb route. */
export function thumb(ref, { w = 320, alt = "", cls = "" } = {}) {
  const box = E("span", { class: "fm-thumb " + cls });
  const none = () => put(box, icon("image", 20));
  if (!ref || !ref.src) { none(); return box; }
  const img = E("img", { src: thumbUrl(ref, w), alt, loading: "lazy", on: { error: none, load: () => { if (img.naturalWidth <= 1) none(); } } });
  box.append(img);
  return box;
}
export { fileUrl };

/** Text box that grows with its content. */
export function area(value, onInput, { rows = 3, placeholder, label, max = 520, cls = "", readOnly } = {}) {
  const el = E("textarea", { class: "area fm-area " + cls, rows, placeholder, "aria-label": label, value: value ?? "", readOnly });
  const grow = () => { el.style.height = "auto"; if (el.scrollHeight) el.style.height = Math.min(max, el.scrollHeight + 2) + "px"; };
  el.addEventListener("input", () => { grow(); onInput && onInput(el.value); });
  el.set = (v) => { if (el.value !== v && document.activeElement !== el) { el.value = v; grow(); } };
  requestAnimationFrame(grow);
  return el;
}

export function input(value, onInput, props = {}) {
  const el = E("input", { class: "inp", type: "text", value: value ?? "", autocomplete: "off", ...props });
  el.addEventListener(props.type === "number" ? "change" : "input", () => onInput(el.value, el));
  el.set = (v) => { if (document.activeElement !== el) el.value = v ?? ""; };
  return el;
}

/** Text of any error for the user. */
export const errText = (e) => (e && (e.message || e.code)) || t("films.err.unknown");

export function errorBox(e, retry) {
  return E("div", { class: "fm-err", role: "alert" }, icon("warn", 17), E("div", { class: "fm-grow" }, E("b", { text: errText(e) }),
    e && e.code ? E("small", { text: e.code }) : null), retry ? btn(t("films.retry"), retry) : null);
}

export const spinner = (text) => E("div", { class: "fm-wait", role: "status" }, E("i", { class: "fm-spin" }), text || t("films.loading"));

export function empty(iconName, title, text, ...kids) {
  return E("div", { class: "empty fm-empty" }, icon(iconName, 30), E("b", { text: title }), text ? E("p", { text }) : null, kids.length ? E("div", { class: "row fm-center" }, kids) : null);
}

/** Findings and issues as a list; click runs onPick. */
export function findingList(list, onPick) {
  if (!list || !list.length) return null;
  const tone = { block: "e", error: "e", confirm: "w", warn: "w", info: "i" };
  return E("ul", { class: "fm-findings" }, list.map((f) => {
    const own = f.text || f.message || f.code || String(f);
    const lead = [f.block && t("films.block_n", { n: f.block }), f.line && t("films.line_n", { n: f.line })].filter((x) => x && !own.includes(x));
    const text = [...lead, own].join("：");
    return E("li", { class: tone[f.level] || "w" }, onPick ? E("button", { type: "button", class: "fm-link", text, on: { click: () => onPick(f) } }) : text);
  }));
}

/** Findings that a refused request carries, in whatever key the route used. */
export function errFindings(e) {
  const d = (e && e.details) || {};
  const list = d.findings || d.issues || d.errors || [];
  return Array.isArray(list) ? list.map((x) => (typeof x === "string" ? { text: x } : x)) : [];
}

/** Cards of a draft as [key, number, card]. */
export function cardList(cards, kind = "image") {
  return Object.keys(cards || {}).filter((k) => k.startsWith(kind + ":") && cards[k])
    .map((k) => [k, Number(k.split(":")[1]), cards[k]]).sort((a, b) => a[1] - b[1]);
}
export const cardName = (key, card) => (card && (card.desc || card.name)) || key;
export function cardLabel(key, card) {
  const [kind, n] = key.split(":");
  const name = card && (card.desc || card.name);
  return t(`films.card.${kind}`, { n }) + (name ? " " + name : "");
}

/** Save a text as a file on this device. */
export function download(name, text, mime = "text/markdown") {
  const url = URL.createObjectURL(new Blob([text], { type: mime + ";charset=utf-8" }));
  const a = E("a", { href: url, download: name });
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 30000);
}

export function pickFile(accept, { multiple = false } = {}) {
  return new Promise((done) => {
    const el = E("input", { type: "file", accept, multiple, class: "sr-only", tabIndex: -1 });
    el.addEventListener("change", () => { done([...el.files]); el.remove(); });
    el.addEventListener("cancel", () => { done([]); el.remove(); });
    document.body.append(el);
    el.click();
  });
}

/** Drop zone behaviour: onFiles gets the dropped files, onText a dropped text. */
export function dropZone(el, { onFiles, onText }) {
  let depth = 0;
  const hot = (on) => el.classList.toggle("hot", on);
  el.addEventListener("dragenter", (ev) => { ev.preventDefault(); depth++; hot(true); });
  el.addEventListener("dragover", (ev) => { ev.preventDefault(); ev.dataTransfer.dropEffect = "copy"; });
  el.addEventListener("dragleave", () => { if (--depth <= 0) { depth = 0; hot(false); } });
  el.addEventListener("drop", (ev) => {
    ev.preventDefault(); ev.stopPropagation(); depth = 0; hot(false);
    if (ev.dataTransfer.files.length) onFiles([...ev.dataTransfer.files]);
    else if (onText) { const s = ev.dataTransfer.getData("text/plain"); if (s) onText(s); }
  });
}

export const local = {
  get(key) { try { return JSON.parse(localStorage.getItem("h3tela." + key)); } catch { return null; } },
  set(key, v) { try { localStorage.setItem("h3tela." + key, JSON.stringify(v)); } catch { /* full or blocked storage is no reason to stop */ } },
  del(key) { try { localStorage.removeItem("h3tela." + key); } catch { /* same */ } },
};

/** These parts are also shown in other views, so the style sheet looks after itself. */
export function ensureCss() {
  const href = "/static/css/films.css";
  if (!document.querySelector(`link[href^="${href}"]`)) document.head.append(E("link", { rel: "stylesheet", href }));
}
