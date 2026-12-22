// Helpers shared by the modules of the generate view.
import { h, fmtTime, fmtBytes } from "../core/dom.js";
import * as store from "../core/store.js";
import * as draft from "../core/draft.js";
import * as check from "../core/check.js";
import * as events from "../core/events.js";
import { get as apiGet, fileUrl, thumbUrl } from "../core/api.js";
import { t, has } from "../core/i18n.js";
import { s2t } from "../core/s2t.js";

export const LIMIT = { image: 9, video: 3, audio: 3 };
export const REF_MODES = ["multi", "replace"];
export const ACTIVE = ["queued", "preparing", "submitting", "running", "joining"];
export const FINISHED = ["done", "reused", "error", "canceled"];
export const LS = "h3tela.";

// The parts of this view can be embedded in other views, so the style sheet looks after itself.
export function ensureCss() {
  const href = "/static/css/generate.css";
  if ([...document.styleSheets].some((s) => (s.href || "").includes(href))) return;
  if (document.querySelector(`link[href^="${href}"]`)) return;
  document.head.append(h("link", { rel: "stylesheet", href }));
}

export const isRef = (mode) => REF_MODES.includes(mode);
export const cardKind = (key) => key.split(":")[0];
export const cardNo = (key) => Number(key.split(":")[1]);
export const cardLabel = (key) => t(`gen.card.${cardKind(key)}`, { n: cardNo(key) });
export const cardTag = (key) => `<${{ image: "Picture", video: "Video", audio: "Audio" }[cardKind(key)]} ${cardNo(key)}>`;
export const refKey = (ref) => (ref ? `${ref.src}/${ref.path}` : "");
export const baseName = (ref) => (ref ? ref.path.split("/").pop() : "");

/** Card keys that are filled, in slot order; `kinds` limits them. */
export function filled(d, kinds = ["image", "video", "audio"]) {
  const out = [];
  for (const kind of kinds) for (let n = 1; n <= LIMIT[kind]; n++) if (d.cards[`${kind}:${n}`]) out.push(`${kind}:${n}`);
  return out;
}

/** Read a dotted path of a draft. */
export function read(obj, path) {
  return path.split(".").reduce((o, k) => (o == null ? undefined : o[k]), obj);
}

/** Write a dotted path into a plain object (own copies only, never into the shared draft). */
export function write(obj, path, value) {
  const keys = path.split(".");
  const last = keys.pop();
  let o = obj;
  for (const k of keys) o = o[k] ??= {};
  if (value === undefined) delete o[last];
  else o[last] = value;
  return obj;
}

export const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
export const clone = (x) => JSON.parse(JSON.stringify(x));

// ---- catalog ---------------------------------------------------------------------------------
export const catalog = () => store.get("catalog")?.catalog || null;
export const modeInfo = (mode) => catalog()?.modes?.[mode] || null;
export const isLocal = () => !!store.get("about")?.local;

export function range(path, fallback) {
  const r = store.get("catalog")?.ranges || {};
  const got = r[path] || r[path.replace(/^form\./, "")] || {};
  const out = { ...fallback };
  for (const k of ["min", "max", "step", "values"]) if (got[k] != null) out[k] = got[k];
  return out;
}

export const presetsOf = (mode) => modeInfo(mode)?.presets || [];
export const presetOf = (mode, id) => presetsOf(mode).find((p) => p.id === (id || "turbo8")) || null;
export function presetSteps(p) {
  if (!p?.knots) return 0;
  const list = Array.isArray(p.knots) ? p.knots : String(p.knots).split(",");
  return list.length - 1;
}
const PRESET_IDS = ["turbo8", "std25", "default", "pika6", "remake"];
/** One name per preset in all modes; the engine calls the same one "加速 LoRA" here and "Turbo 8 步" there. */
export const presetName = (id, name = "") => (PRESET_IDS.includes(id) ? t(`gen.preset.${id}`) : zh(name || id));
/** The same name for the text a finished result carries. */
export function presetText(text) {
  for (const mode of Object.values(catalog()?.modes || {})) {
    const hit = (mode.presets || []).find((p) => p.name === text || zh(p.name) === zh(text));
    if (hit) return presetName(hit.id, hit.name);
  }
  return zh(text);
}
/** Text of a server list, shown in Traditional Chinese; the value itself is never converted. */
export const zh = (text) => s2t(String(text ?? ""));

// ---- numbers and texts --------------------------------------------------------------------------
export const num = (x, digits = 2) => String(Number(Number(x || 0).toFixed(digits)));
export const sec = (x, digits = 2) => t("gen.sec", { n: num(x, digits) });

export function infoLine(card) {
  const i = card.info || {};
  const kind = i.kind;
  const bits = [];
  if (kind !== "image" && i.duration) bits.push(sec(i.duration));
  if (i.w && i.h) bits.push(`${i.w}×${i.h}`);
  if (kind === "video" && i.fps) bits.push(`${num(i.fps)} fps`);
  if (kind === "video") bits.push(t(i.has_audio ? "gen.hasAudio" : "gen.noAudio"));
  if (i.size) bits.push(fmtBytes(i.size));
  return bits.join(" · ");
}

/** Position in a clip: 0:05.2 */
export const clock = fmtTime;

export const errText = (e) => (e?.message ? String(e.message) : t("gen.err.unknown"));

/** Issue text: our own wording when there is one for the code, else the text of the server. */
export function issueText(i) {
  const key = `issue.${i.code}`;
  return has(key) ? t(key, { ...(i.details || {}), text: i.text }) : i.text;
}

/** Real start and end of a card in seconds. */
export function span(card) {
  const dur = card?.info?.duration || 0;
  const [a, b] = card?.trim || [0, 0];
  return [a || 0, b || dur];
}

// ---- running jobs of a workspace -------------------------------------------------------------------
export function jobsOf(ws) {
  const map = store.get("jobs");
  return map ? [...map.values()].filter((r) => r.ws === ws) : [];
}

// ---- signals between timeline and stage -------------------------------------------------------------
const lines = new Map();
/** Small per-workspace channel: `seek {t}`, `play {a, b}`, `range {a, b}`. emit tells how many listened. */
export function channel(ws) {
  if (!lines.has(ws)) {
    const subs = new Map();
    lines.set(ws, {
      on(type, fn) {
        if (!subs.has(type)) subs.set(type, new Set());
        subs.get(type).add(fn);
        return () => subs.get(type).delete(fn);
      },
      emit(type, data) {
        const all = [...(subs.get(type) || [])];
        all.forEach((fn) => fn(data));
        return all.length;
      },
    });
  }
  return lines.get(ws);
}

// ---- at most four <video> elements with a source -------------------------------------------------------
const POOL_MAX = 4;
const pool = new Map(); // element -> {src, prio, visible, poster}
let seer = null;

function assign() {
  for (const el of [...pool.keys()]) if (!el.isConnected && pool.get(el).seen) drop(el);
  const want = [...pool].filter(([, v]) => v.src && v.visible).sort((a, b) => b[1].prio - a[1].prio);
  const keep = new Set(want.slice(0, POOL_MAX).map(([el]) => el));
  for (const [el, v] of pool) {
    if (keep.has(el)) continue;
    if (el.getAttribute("src")) {
      v.at = el.currentTime || 0;
      el.pause();
      el.removeAttribute("src");
      el.load();
    }
  }
  for (const [el, v] of pool) {
    if (!keep.has(el) || el.getAttribute("src") === v.src) continue;
    const at = v.last === v.src ? v.at || 0 : 0;
    v.last = v.src;
    el.src = v.src;
    if (at) el.addEventListener("loadedmetadata", () => { el.currentTime = at; }, { once: true });
    v.onattach?.(el);
  }
}

function drop(el) {
  const v = pool.get(el);
  if (!v) return;
  seer?.unobserve(el);
  pool.delete(el);
  if (el.getAttribute("src")) { el.pause(); el.removeAttribute("src"); el.load(); }
}

/** Give a video element a source; it is taken away while the element is out of sight or others matter more. */
export function setVideo(el, src, { prio = 1, onattach } = {}) {
  if (!seer) {
    seer = new IntersectionObserver((list) => {
      for (const e of list) {
        const v = pool.get(e.target);
        if (v) { v.visible = e.isIntersecting; v.seen ||= e.isIntersecting; }
      }
      assign();
    }, { rootMargin: "120px" });
  }
  const old = pool.get(el);
  if (old) Object.assign(old, { src, prio, onattach });
  else { pool.set(el, { src, prio, onattach, visible: false }); seer.observe(el); }
  assign();
}
export function freeVideo(el) { drop(el); assign(); }

// ---- background tasks of the server ------------------------------------------------------------------
/** Wait for a server task. Events are the fast way, a slow poll covers a missed one. */
export function waitTask(first, { onProgress, signal } = {}) {
  return new Promise((resolve, reject) => {
    let timer = 0;
    let off = () => {};
    let over = false;
    const end = (fn, x) => { if (over) return; over = true; clearInterval(timer); off(); fn(x); };
    const look = (task) => {
      if (!task || task.id !== first.id) return;
      onProgress?.(task);
      if (task.state === "done") end(resolve, task.result);
      else if (task.state === "error") end(reject, new Error(task.error?.message || t("gen.err.task")));
      else if (task.state === "canceled") end(reject, Object.assign(new Error(t("gen.err.canceled")), { code: "canceled" }));
    };
    off = events.on("task", look);
    timer = setInterval(() => apiGet(`/api/tasks/${first.id}`).then(look).catch((e) => {
      if (e.status === 404) end(reject, new Error(t("gen.err.taskGone")));
    }), 3000);
    signal?.addEventListener("abort", () => end(reject, Object.assign(new Error(t("gen.err.canceled")), { code: "canceled" })));
    events.poke();
    look(first);
  });
}

export function insertTag(ws, key) {
  window.dispatchEvent(new CustomEvent("h3:prompt-insert", { detail: { ws, text: cardTag(key) } }));
}

export { draft, check, store, events, fileUrl, thumbUrl, t };
