// The eight saved drafts (docs/ARCHITECTURE.md 4.4 and 9.1). A draft is never changed in place:
// every change gives a new object along the changed path, so get(ws) can be kept as a snapshot.
import * as api from "./api.js";
import * as events from "./events.js";
import * as store from "./store.js";
import { uid } from "./dom.js";
import { ask, toast } from "./ui.js";
import { t } from "./i18n.js";

export const WS = ["multi", "replace", "fl", "t2v", "md", "pack", "story", "rfilm"];

const CLIENT = uid();
const SAVE_MS = 900;
const RETRY = [2000, 5000, 10000, 15000];
const KEY = (ws) => `h3tela.unsaved.${ws}`;
const slots = Object.fromEntries(WS.map((ws) => [ws, {
  rev: 0, draft: null, edits: 0, saved: 0, timer: 0, saving: null, tries: 0, asking: null, error: "", late: null, fns: new Set(),
}]));

// ---------------------------------------------------------------- local copy and state

const keepLocal = {};
function keep(ws) {
  const s = slots[ws];
  const write = () => {
    clearTimeout(keepLocal[ws]);
    keepLocal[ws] = 0;
    if (s.edits === s.saved) return;
    try { localStorage.setItem(KEY(ws), JSON.stringify({ base_rev: s.rev, draft: s.draft })); } catch { /* full or private */ }
  };
  // a long md would make every key press slow; its copy is written a moment later
  if ((s.draft.form?.md?.text || "").length < 60000) write();
  else if (!keepLocal[ws]) keepLocal[ws] = setTimeout(write, 300);
}

function forget(ws) {
  clearTimeout(keepLocal[ws]);
  keepLocal[ws] = 0;
  try { localStorage.removeItem(KEY(ws)); } catch { /* private */ }
}

function mark() {
  const open = WS.filter((w) => unsaved(w));
  const now = store.get("unsaved") || [];
  if (open.join() !== now.join()) store.set("unsaved", open);
}

/** True while the newest change of this workspace is not on the server. The store key `unsaved` lists them. */
export function unsaved(ws) {
  return slots[ws].edits !== slots[ws].saved;
}

/** Text of the last failed save, "" when it went well. */
export const saveError = (ws) => slots[ws].error;

export function get(ws) {
  return slots[ws].draft;
}

/** fn(draft, origin); origin is what the caller of patch or replace gave, or "server", "remote", "reset", "apply". */
export function on(ws, fn) {
  slots[ws].fns.add(fn);
  return () => slots[ws].fns.delete(fn);
}

function tell(ws, origin) {
  const s = slots[ws];
  for (const fn of [...s.fns]) { try { fn(s.draft, origin); } catch (err) { console.error(err); } }
}

/** Takes a document of the server without marking it as changed. */
function adopt(ws, doc, origin) {
  const s = slots[ws];
  clearTimeout(s.timer);
  s.rev = doc.rev;
  s.draft = doc.draft;
  s.saved = s.edits;
  s.tries = 0;
  s.error = "";
  s.late = null;
  forget(ws);
  mark();
  tell(ws, origin);
}

// ---------------------------------------------------------------- changes

/** Same content, whatever the order of the keys. */
function same(a, b) {
  if (a === b) return true;
  if (!isObject(a) || !isObject(b) || Array.isArray(a) !== Array.isArray(b)) return false;
  const ka = Object.keys(a), kb = Object.keys(b);
  return ka.length === kb.length && ka.every((k) => k in b && same(a[k], b[k]));
}

const isObject = (v) => v !== null && typeof v === "object";
const pathParts = (path) => (Array.isArray(path) ? path : String(path).split("."));

export function read(obj, path) {
  let v = obj;
  for (const k of pathParts(path)) { if (!isObject(v)) return undefined; v = v[k]; }
  return v;
}

function write(obj, parts, value) {
  const [key, ...rest] = parts;
  const copy = Array.isArray(obj) ? [...obj] : { ...(isObject(obj) ? obj : {}) };
  if (rest.length) copy[key] = write(copy[key], rest, value);
  else if (value !== undefined) copy[key] = value;
  else if (Array.isArray(copy)) copy.splice(Number(key), 1);
  else delete copy[key];
  return copy;
}

function changed(ws, draft, origin) {
  const s = slots[ws];
  s.draft = draft;
  s.edits++;
  s.late = null;
  keep(ws);
  mark();
  tell(ws, origin);
  plan(ws, SAVE_MS);
}

/** patch("fl", "form.window.on", true, "controls"); undefined deletes a key or an array entry. */
export function patch(ws, path, value, origin = "") {
  const s = slots[ws];
  if (!s.draft) return;
  if (value !== undefined && !isObject(value) && read(s.draft, path) === value) return;
  if (value === undefined && read(s.draft, path) === undefined) return;
  changed(ws, write(s.draft, pathParts(path), value), origin);
}

/** Several changes with one notification: edit(ws, (set) => { set("form.first", 2); set("form.last", 1); }). */
export function edit(ws, fn, origin = "") {
  const s = slots[ws];
  if (!s.draft) return;
  let draft = s.draft;
  fn((path, value) => { draft = write(draft, pathParts(path), value); }, () => draft);
  if (draft !== s.draft) changed(ws, draft, origin);
}

/** Puts another complete draft into the workspace and saves it. */
export function replace(ws, draft, origin = "") {
  changed(ws, { ...draft, ws }, origin);
}

// ---------------------------------------------------------------- saving

function plan(ws, ms) {
  const s = slots[ws];
  clearTimeout(s.timer);
  s.timer = setTimeout(() => { s.timer = 0; save(ws); }, ms);
}

/** data-field of the focused control if its value differs between the two drafts. */
function focusedPath(ws, a, b) {
  const box = document.activeElement?.closest?.("[data-field]");
  if (!box || !document.activeElement.matches("input,textarea,select,[contenteditable]")) return "";
  const path = box.dataset.field;
  return path && !same(read(a, path), read(b, path)) ? path : "";
}

function takeNormalized(ws, draft) {
  const s = slots[ws];
  if (same(draft, s.draft)) return;
  const path = focusedPath(ws, s.draft, draft);
  if (!path) { s.draft = draft; tell(ws, "server"); return; }
  // the user is still in this field: keep the text there and correct it when the field is left
  s.draft = write(draft, pathParts(path), read(s.draft, path));
  tell(ws, "server");
  s.late = draft;
  const el = document.activeElement;
  el.addEventListener("blur", () => {
    if (s.late !== draft) return;
    s.late = null;
    s.draft = draft;
    tell(ws, "server");
  }, { once: true });
}

/** Asks which version stays. Resolves to true when page and server agree again. */
async function conflict(ws, current) {
  const s = slots[ws];
  if (s.asking) return s.asking;
  s.asking = (async () => {
    const doc = current?.draft ? current : (await api.get("/api/drafts")).drafts[ws];
    const r = await ask({
      title: t("shell.draft.conflict", { name: t(`shell.ws.${ws}`) }),
      body: t("shell.draft.conflictText"),
      buttons: [{ id: "theirs", label: t("shell.draft.theirs"), kind: "ghost" }, { id: "mine", label: t("shell.draft.mine"), kind: "primary" }],
    });
    if (r?.id === "theirs") adopt(ws, doc, "remote");
    else if (r?.id === "mine") { s.rev = doc.rev; keep(ws); } else s.error = t("shell.draft.undecided");
    return r?.id || "";
  })();
  let choice = "";
  try { choice = await s.asking; } catch (err) { s.error = err.message; } finally { s.asking = null; }
  store.set("saveState", { ws, error: s.error });
  return choice === "mine" ? save(ws) : choice === "theirs";
}

async function saveOnce(ws, keepalive) {
  const s = slots[ws];
  const sent = s.draft, at = s.edits;
  try {
    const answer = await api.put(`/api/drafts/${ws}`, { base_rev: s.rev, draft: sent, client: CLIENT }, { keepalive });
    s.rev = answer.rev;
    s.saved = at;
    s.tries = 0;
    s.error = "";
    if (s.edits === at) { forget(ws); mark(); if (answer.draft) takeNormalized(ws, answer.draft); } else keep(ws);
    return true;
  } catch (err) {
    if (err.code === "conflict") {
      const doc = err.details.current;
      if (doc && doc.draft && same(doc.draft, sent)) {      // the answer of our own PUT was lost
        s.rev = doc.rev;
        s.saved = at;
        if (s.edits === at) forget(ws);
        mark();
        return true;
      }
      return { conflict: doc };
    }
    s.error = err.message;
    if (err.status >= 400 && err.status < 500 && err.status !== 408 && err.status !== 429) {
      if (!s.tries) toast(t("shell.draft.refused", { name: t(`shell.ws.${ws}`), text: err.message }), { kind: "error" });
      s.tries++;
      return false;                                        // the same content would be refused again; the next change retries
    }
    plan(ws, RETRY[Math.min(s.tries, RETRY.length - 1)]);
    s.tries++;
    return false;
  }
}

async function save(ws, keepalive = false) {
  const s = slots[ws];
  while (s.saving) await s.saving;
  if (!unsaved(ws)) return true;
  if (s.asking) return false;
  clearTimeout(s.timer);
  s.timer = 0;
  s.saving = saveOnce(ws, keepalive);
  let ok;
  try { ok = await s.saving; } finally { s.saving = null; }
  if (ok && ok !== true) return conflict(ws, ok.conflict);
  store.set("saveState", { ws, error: s.error });
  if (ok === true && unsaved(ws) && !s.timer) plan(ws, SAVE_MS);
  return ok;
}

/** Saves now. Resolves to true when the server has the newest change. Without ws: all workspaces. */
export async function flush(ws) {
  if (!ws) return (await Promise.all(WS.map((w) => flush(w)))).every(Boolean);
  for (let i = 0; i < 5 && unsaved(ws); i++) if (!(await save(ws))) return false;
  return !unsaved(ws);
}

// ---------------------------------------------------------------- load and server side changes

function wanted(doc, copy) {
  return copy && copy.draft && !same(copy.draft, doc.draft);
}

/** Loads all drafts and brings back changes that were not saved before the page was closed. */
export async function load() {
  const { drafts } = await api.get("/api/drafts");
  for (const ws of WS) {
    const doc = drafts?.[ws];
    const s = slots[ws];
    if (!doc) continue;
    if (s.draft && unsaved(ws)) {                            // reload after lost events: keep what the user has
      if (doc.rev !== s.rev) conflict(ws, doc);
      continue;
    }
    if (s.draft && doc.rev === s.rev) continue;
    let copy = null;
    try { copy = JSON.parse(localStorage.getItem(KEY(ws)) || "null"); } catch { copy = null; }
    s.rev = doc.rev;
    s.draft = doc.draft;
    if (!wanted(doc, copy)) { forget(ws); tell(ws, "remote"); continue; }
    s.draft = copy.draft;
    s.edits++;
    tell(ws, "remote");
    if (copy.base_rev === doc.rev) plan(ws, 50);
    else conflict(ws, doc);
  }
  mark();
}

/** The lists of ComfyUI may come after the drafts: a draft without a main model then gets the default, as on the server. */
store.on("catalog", () => {
  const defaults = store.get("catalog")?.defaults || {};
  for (const ws of WS) {
    const s = slots[ws], other = defaults[ws];
    if (!s.draft || s.draft.models.checkpoint || !other?.models.checkpoint || other.form.mode !== s.draft.form.mode) continue;
    s.draft = write(s.draft, ["models", "checkpoint"], other.models.checkpoint);
    tell(ws, "server");
  }
});

async function refresh(ws) {
  const { drafts } = await api.get("/api/drafts");
  const s = slots[ws];
  const doc = drafts?.[ws];
  if (!doc || doc.rev <= s.rev) return;
  if (unsaved(ws) || s.saving) return;                       // the next save meets the conflict
  adopt(ws, doc, "remote");
}

events.on("draft", (d) => {
  if (d.client === CLIENT || !slots[d.ws]) return undefined;
  return d.rev > slots[d.ws].rev ? refresh(d.ws) : undefined;
});

async function action(ws, name, body) {
  await flush(ws);
  const run = () => api.post(`/api/drafts/${ws}/${name}`, { base_rev: slots[ws].rev, ...body });
  let answer;
  try { answer = await run(); } catch (err) {
    if (err.code !== "conflict") throw err;
    const doc = err.details.current?.draft ? err.details.current : (await api.get("/api/drafts")).drafts[ws];
    if (unsaved(ws)) { if (!(await conflict(ws, doc))) throw err; } else adopt(ws, doc, "remote");
    answer = await run();
  }
  return answer;
}

/** Default values, or the parameter set chosen as start value. */
export async function reset(ws) {
  const answer = await action(ws, "reset", {});
  adopt(ws, answer, "reset");
  return answer.draft;
}

/**
 * apply("md", {prompt_job: id}) or apply("fl", {job: id}). Resolves to the changes
 * [{field, label, from, to}]; the list also has .missing = cards whose file is gone.
 */
export async function apply(ws, what) {
  const answer = await action(ws, "apply", what);
  adopt(ws, answer, "apply");
  const changes = answer.changes || [];
  changes.missing = answer.missing || [];
  return changes;
}

// ---------------------------------------------------------------- cards

const EMPTY = { trim: [0, 0], opts: null, role: "", person: "", desc: "", no_bg: false, gone: false };
const FALLBACK_INFO = { kind: "", ext: "", size: 0, w: 0, h: 0, duration: 0, fps: 0, frames: 0, has_audio: false, ratio: "" };

/**
 * setCard("multi", "image:3", x, name): x = Asset, FileRef, {file, name, info} or null (empty the card).
 * Everything that belonged to the old file is reset. A store or cache file becomes an asset first.
 * Resolves to the card.
 */
export async function setCard(ws, key, x, name) {
  const [kind, num] = key.split(":");
  if (!x) {
    edit(ws, (set) => {
      set(`cards.${key}`, undefined);
      if (kind === "image") set(`form.looks.${num}`, undefined);
    }, "card");
    return null;
  }
  let source = x;
  let file = x.file || (x.src && x.path ? { src: x.src, path: x.path } : null);
  if (!file) throw new Error("setCard: no file");
  if (file.src !== "asset" && file.src !== "output") {
    source = await api.post("/api/assets/from", { file, name: name || x.name || "" });
    file = source.file;
  }
  let info = source.info || x.info || null;
  if (!info) info = await api.get(`/api/info/${encodeURIComponent(file.src)}/${file.path.split("/").map(encodeURIComponent).join("/")}`);
  const card = {
    ...EMPTY, trim: [0, 0],
    file: { src: file.src, path: file.path },
    name: name || x.name || (source.names || x.names || [])[0] || file.path.split("/").pop(),
    info: { ...FALLBACK_INFO, ...info },
  };
  edit(ws, (set, now) => {
    set(`cards.${key}`, card);
    if (kind === "image") {
      set(`form.looks.${num}`, undefined);
      const { cards = {}, form } = now();
      const hasVideo = Object.keys(cards).some((k) => k.startsWith("video:"));
      if (ws === "multi" && !hasVideo && form.ratio === "auto" && card.info.ratio) set("form.ratio", card.info.ratio);
      // 首尾幀: the second picture is the last frame unless the user chose otherwise
      if (ws === "fl" && !form.last && form.first && cards[`image:${form.first}`]) {
        const pics = Object.keys(cards).filter((k) => k.startsWith("image:")).map((k) => Number(k.slice(6)));
        if (pics.length === 2) set("form.last", pics.find((n) => n !== form.first));
      }
    }
  }, "card");
  return card;
}

const TAGS = { image: "Picture", video: "Video", audio: "Audio" };

function pointsAt(draft, key) {
  const [kind, num] = key.split(":");
  const f = draft.form || {};
  if (kind === "image" && draft.form?.mode === "fl" && (f.first === Number(num) || f.last === Number(num))) return true;
  if (f.inpaint?.mask === key || f.cn?.src === key || draft.film?.sound === `card:${key}`) return true;
  return new RegExp(`<${TAGS[kind]}\\s+${num}>`, "i").test(`${f.prompt || ""}\n${f.md?.text || ""}`);
}

/** Changes the places of two cards of the same kind; a or b may be empty. */
export function swapCards(ws, a, b) {
  const s = slots[ws];
  const [kind, na] = a.split(":");
  const [kindB, nb] = b.split(":");
  if (a === b || kind !== kindB || !s.draft) return;
  const { cards = {}, form } = s.draft;
  if (!cards[a] && !cards[b]) return;
  edit(ws, (set) => {
    set(`cards.${a}`, cards[b]);
    set(`cards.${b}`, cards[a]);
    if (kind === "image") {
      set(`form.looks.${na}`, form.looks?.[nb]);
      set(`form.looks.${nb}`, form.looks?.[na]);
    }
  }, "card");
  if (pointsAt(s.draft, a) || pointsAt(s.draft, b)) toast(t("shell.card.swapped"), { kind: "warn" });
}

// ---------------------------------------------------------------- leaving the page

document.addEventListener("visibilitychange", () => { if (document.hidden) flush(); });
window.addEventListener("pagehide", () => {
  for (const ws of WS) {
    if (!unsaved(ws) || slots[ws].saving) continue;
    const size = JSON.stringify(slots[ws].draft).length * 3;
    save(ws, size < 60000);                                   // keepalive requests may hold 64 KiB at most
  }
});
