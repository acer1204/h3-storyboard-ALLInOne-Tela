// Uploads into media cards. The state lives here, so changing the view does not lose a running upload.
import { upload } from "../core/api.js";
import { t } from "../core/i18n.js";
import { toast } from "../core/ui.js";
import * as draft from "../core/draft.js";
import { LIMIT, cardKind, cardNo, cardLabel, errText } from "./util.js";

export const TYPES = {
  image: ["png", "jpg", "jpeg", "webp", "bmp"],
  video: ["mp4", "mov", "mkv", "webm", "m4v", "avi"],
  audio: ["wav", "mp3", "flac", "m4a", "ogg", "aac"],
};
export const ACCEPT = {
  image: "image/png,image/jpeg,image/webp,image/bmp",
  video: "video/mp4,video/quicktime,video/webm,.mp4,.mov,.mkv,.webm,.m4v,.avi",
  audio: "audio/*,.wav,.mp3,.flac,.m4a,.ogg,.aac",
};

const state = new Map(); // "<ws>|<card>" -> {name, p, error, abort}
const subs = new Set();
let queue = [];
let working = false;

export const uploadOf = (ws, key) => state.get(`${ws}|${key}`) || null;
export function onUpload(fn) { subs.add(fn); return () => subs.delete(fn); }
const tell = (ws, key) => subs.forEach((fn) => fn(ws, key));

function put(ws, key, value) {
  if (value) state.set(`${ws}|${key}`, value);
  else state.delete(`${ws}|${key}`);
  tell(ws, key);
}

export function dismiss(ws, key) {
  const s = uploadOf(ws, key);
  if (!s) return;
  s.abort?.abort();
  queue = queue.filter((q) => !(q.ws === ws && q.key === key));
  put(ws, key, null);
}

export function kindOf(file) {
  const ext = (file.name.split(".").pop() || "").toLowerCase();
  for (const [kind, list] of Object.entries(TYPES)) if (list.includes(ext)) return kind;
  const major = (file.type || "").split("/")[0];
  // A pasted picture has a type but often no useful name.
  return /^image\/(png|jpe?g|webp|bmp)$/.test(file.type) ? "image" : major === "video" || major === "audio" ? major : "";
}

const natural = new Intl.Collator("zh-Hant", { numeric: true, sensitivity: "base" });

const free = (ws, key) => !draft.get(ws).cards[key] && !uploadOf(ws, key);

/**
 * Put files into cards. The first file of the kind of `target` goes into that cell, the others into the
 * following empty ones; other kinds go to their own first empty cells. What finds no place is reported.
 */
export function fill(ws, target, files, kinds = ["image", "video", "audio"], max = {}) {
  const list = [...files].sort((a, b) => natural.compare(a.name, b.name));
  const bad = [];
  let left = 0;
  const groups = { image: [], video: [], audio: [] };
  for (const f of list) {
    const kind = kindOf(f);
    if (kind && kinds.includes(kind)) groups[kind].push(f);
    else bad.push(f.name);
  }
  for (const [kind, group] of Object.entries(groups)) {
    if (!group.length) continue;
    const here = target && cardKind(target) === kind ? cardNo(target) : 0;
    const cells = [];
    if (here) cells.push(here);
    for (let n = 1; n <= (max[kind] || LIMIT[kind]); n++) if (n > here && free(ws, `${kind}:${n}`)) cells.push(n);
    if (!here) cells.sort((a, b) => a - b);
    group.forEach((file, i) => {
      if (i >= cells.length) { left++; return; }
      start(ws, `${kind}:${cells[i]}`, file);
    });
  }
  if (left) toast(t("gen.up.left", { n: left }), { kind: "warn", ms: 7000 });
  if (bad.length) {
    const heic = bad.some((n) => /\.hei[cf]$/i.test(n));
    toast(t(heic ? "gen.up.heic" : "gen.up.badType", { names: bad.slice(0, 3).join("、"), n: bad.length }), { kind: "error", ms: 8000 });
  }
}

function start(ws, key, file) {
  dismiss(ws, key);
  put(ws, key, { name: file.name, p: 0, error: "" });
  queue.push({ ws, key, file });
  work();
}

async function work() {
  if (working) return;
  working = true;
  while (queue.length) {
    const { ws, key, file } = queue.shift();
    const s = uploadOf(ws, key);
    if (!s) continue;
    s.abort = new AbortController();
    try {
      const name = file.name || `paste.${(file.type.split("/")[1] || "png").replace("jpeg", "jpg")}`;
      const asset = await upload(`/api/assets?name=${encodeURIComponent(name)}`, file, {
        signal: s.abort.signal,
        onProgress: (part) => { s.p = part; tell(ws, key); },
      });
      if (uploadOf(ws, key) !== s) continue;
      put(ws, key, null);
      await draft.setCard(ws, key, asset, name);
    } catch (e) {
      if (uploadOf(ws, key) !== s) continue;
      s.error = errText(e);
      s.abort = null;
      tell(ws, key);
      toast(t("gen.up.failed", { card: cardLabel(key), text: s.error }), { kind: "error", ms: 9000 });
    }
  }
  working = false;
}
