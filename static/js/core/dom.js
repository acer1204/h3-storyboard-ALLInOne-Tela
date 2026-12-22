// DOM helpers. Text always goes in as text nodes, never as HTML.
const PROPS = new Set(["value", "checked", "disabled", "selected", "muted", "loop", "autoplay", "controls",
  "readOnly", "multiple", "open", "hidden", "indeterminate", "playsInline", "volume", "currentTime",
  "draggable", "spellcheck", "tabIndex", "htmlFor", "srcObject", "defaultValue"]);
const ALIAS = { className: "class", readonly: "readOnly", playsinline: "playsInline", tabindex: "tabIndex", for: "htmlFor" };
const URLS = new Set(["href", "src", "action", "formaction", "poster"]);

export const $ = (sel, root = document) => root.querySelector(sel);
export const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

function append(el, child) {
  if (child === null || child === undefined || child === false || child === true) return;
  if (Array.isArray(child)) child.forEach((c) => append(el, c));
  else el.append(child instanceof Node ? child : document.createTextNode(String(child)));
}

/**
 * h("button", {class: "btn", onclick: fn, "data-field": "form.seconds"}, "text", node, [more])
 * Values null, undefined and false leave an attribute out; children of these kinds are skipped.
 */
export function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  const late = [];
  for (const [rawName, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined) continue;
    const name = ALIAS[rawName] || rawName;
    if (name.startsWith("on") && typeof value === "function") {
      el.addEventListener(name.slice(2).toLowerCase(), value);
    } else if (name === "style" && typeof value === "object") {
      for (const [k, v] of Object.entries(value)) {
        if (v === null || v === undefined) continue;
        if (k.startsWith("--") || k.includes("-")) el.style.setProperty(k, String(v));
        else el.style[k] = typeof v === "number" && !["opacity", "zIndex", "flex", "order"].includes(k) ? `${v}px` : v;
      }
    } else if (name === "dataset") {
      for (const [k, v] of Object.entries(value)) if (v !== null && v !== undefined) el.dataset[k] = v;
    } else if (name === "class") {
      const text = Array.isArray(value) ? value.filter(Boolean).join(" ") : value;
      if (text) el.setAttribute("class", text);
    } else if (PROPS.has(name)) {
      late.push([name, value]);
    } else if (value === false) {
      if (name.startsWith("aria-")) el.setAttribute(name, "false");
    } else if (URLS.has(name) && /^\s*(javascript|vbscript|data:text\/html)/i.test(String(value))) {
      continue;
    } else {
      el.setAttribute(name, value === true ? (name.startsWith("aria-") ? "true" : "") : String(value));
    }
  }
  children.forEach((c) => append(el, c));
  for (const [name, value] of late) el[name] = value;      // after the children: select.value needs its options
  return el;
}

export function clear(el) {
  el.replaceChildren();
  return el;
}

const keyedMaps = new WeakMap();

/** Positions (indexes into list) that form the longest increasing run; these nodes need no move. */
function stay(list) {
  const tails = [], prev = new Array(list.length).fill(-1);
  list.forEach((v, i) => {
    if (v < 0) return;
    let lo = 0, hi = tails.length;
    while (lo < hi) { const mid = (lo + hi) >> 1; if (list[tails[mid]] < v) lo = mid + 1; else hi = mid; }
    prev[i] = lo ? tails[lo - 1] : -1;
    tails[lo] = i;
  });
  const keep = new Set();
  for (let i = tails.length ? tails[tails.length - 1] : -1; i >= 0; i = prev[i]) keep.add(i);
  return keep;
}

/**
 * Keeps the children of parent equal to list, one node per key, without rebuilding or moving
 * nodes that can stay. createFn(item, index) -> Element runs once per key; updateFn(el, item, index)
 * runs for every item on every call, right after creation too. The whole parent belongs to keyed():
 * other children are removed.
 */
export function keyed(parent, list, keyFn, createFn, updateFn) {
  const old = keyedMaps.get(parent) || new Map();
  const next = new Map();
  const order = new Map([...parent.childNodes].map((n, i) => [n, i]));
  const active = document.activeElement;
  const hadFocus = active && active !== parent && parent.contains(active);
  const els = list.map((item, i) => {
    let key = keyFn(item, i);
    while (next.has(key)) key = `${key}\u0000`;             // double keys must not lose an entry
    const el = old.get(key) || createFn(item, i);
    next.set(key, el);
    return el;
  });
  const wanted = new Set(els);
  for (const node of [...parent.childNodes]) if (!wanted.has(node)) node.remove();
  const pos = els.map((el) => (el.parentNode === parent ? order.get(el) : -1));
  const keep = stay(pos);
  let after = null;
  for (let i = els.length - 1; i >= 0; i--) {
    if (!keep.has(i)) parent.insertBefore(els[i], after);
    after = els[i];
  }
  keyedMaps.set(parent, next);
  if (updateFn) list.forEach((item, i) => updateFn(els[i], item, i));
  if (hadFocus && document.activeElement !== active && parent.contains(active)) {
    active.focus({ preventScroll: true });
  }
  return els;
}

/** Runs fn once, ms after the last call. The result has cancel() and flush(). */
export function debounce(fn, ms) {
  let timer = 0, args = null;
  const run = () => { timer = 0; const a = args; args = null; return fn(...a); };
  const out = (...a) => { args = a; clearTimeout(timer); timer = setTimeout(run, ms); };
  out.cancel = () => { clearTimeout(timer); timer = 0; args = null; };
  out.flush = () => { if (timer) { clearTimeout(timer); return run(); } return undefined; };
  return out;
}

/** Runs fn at most once per ms, the last call always gets through. */
export function throttle(fn, ms) {
  let last = 0, timer = 0, args = null;
  const run = () => { timer = 0; last = Date.now(); const a = args; args = null; fn(...a); };
  const out = (...a) => {
    args = a;
    const wait = last + ms - Date.now();
    if (wait <= 0 && !timer) run();
    else if (!timer) timer = setTimeout(run, Math.max(0, wait));
  };
  out.cancel = () => { clearTimeout(timer); timer = 0; args = null; };
  return out;
}

const two = (n) => String(n).padStart(2, "0");

/** Clock text for a position in a video: 0:05.2, 1:02:03.0; digits = decimals of the seconds. */
export function fmtTime(sec, digits = 1) {
  const f = 10 ** digits;
  let units = Math.max(0, Math.round((Number(sec) || 0) * f));
  const frac = units % f;
  units = (units - frac) / f;
  const s = units % 60, m = Math.floor(units / 60) % 60, hh = Math.floor(units / 3600);
  const tail = digits ? `.${String(frac).padStart(digits, "0")}` : "";
  return `${hh ? `${hh}:${two(m)}` : m}:${two(s)}${tail}`;
}

/** Length in words: 5.2 秒, 3 分 34 秒, 1 小時 5 分. */
export function fmtDur(sec) {
  const v = Math.max(0, Number(sec) || 0);
  if (v < 60) return `${v < 10 && v % 1 ? Number(v.toFixed(1)) : Math.round(v)} 秒`;
  const s = Math.round(v);
  if (s < 3600) return `${Math.floor(s / 60)} 分${s % 60 ? ` ${s % 60} 秒` : ""}`;
  const m = Math.round((s % 3600) / 60);
  return `${Math.floor(s / 3600)} 小時${m ? ` ${m} 分` : ""}`;
}

export function fmtBytes(n) {
  let v = Number(n) || 0, i = 0;
  const units = ["B", "KB", "MB", "GB", "TB"];
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i++; }
  return `${i < 2 || v >= 100 ? Math.round(v) : v.toFixed(1)} ${units[i]}`;
}

/** Local date and time; today only the time, another year with the year. */
export function fmtDate(ms) {
  if (!ms) return "";
  const d = new Date(ms), now = new Date();
  const time = `${two(d.getHours())}:${two(d.getMinutes())}`;
  if (d.toDateString() === now.toDateString()) return `今天 ${time}`;
  const day = `${two(d.getMonth() + 1)}/${two(d.getDate())}`;
  return `${d.getFullYear() === now.getFullYear() ? "" : `${d.getFullYear()}/`}${day} ${time}`;
}

/** 32 hex characters. Works without a secure context (phone over http). */
export function uid() {
  const b = crypto.getRandomValues(new Uint8Array(16));
  return Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");
}
