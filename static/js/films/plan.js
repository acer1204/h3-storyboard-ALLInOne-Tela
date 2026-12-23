// The storyboard md of the draft "md": plan from the server, loading, structure edits, export.
import { t } from "../core/i18n.js";
import { post } from "../core/api.js";
import * as draft from "../core/draft.js";
import { toast, ask } from "../core/ui.js";
import { MARK, renumber, newDoc } from "./doc.js";
import { clone, download, errText } from "./util.js";

export const WS = "md";
export const MAX_BYTES = 4 * 1024 * 1024;
const PLAN_MS = 60000;

const state = { plan: null, error: null, loading: false, writing: false };
const subs = new Set();
let users = 0, off = null, timer = 0, seq = 0, sig = "", queue = Promise.resolve();

export const getPlan = () => state;
/** The plan of the text in the draft; null while a new text is still being read. */
export const currentPlan = () => (state.text === draft.get(WS).form.md.text ? state.plan : null);
export function onPlan(fn) { subs.add(fn); return () => subs.delete(fn); }
const tell = () => { for (const fn of [...subs]) fn(state); };

/** Everything that can change the plan; prompt edits and AI fields do not. */
function signature(d) {
  const { edits, ...md } = d.form.md;
  return JSON.stringify([{ ...d.form, prompt: "", neg: "", looks: null, md }, d.film, Object.entries(d.cards || {}).map(([k, c]) => [k, c.file, c.trim, c.gone])]);
}

export function watchPlan() {
  if (users++ === 0) {
    sig = "";
    off = draft.on(WS, (d, origin) => check(origin));
    check("", 0);
  }
  return () => {
    if (--users > 0) return;
    if (off) off();
    off = null; seq++; clearTimeout(timer); state.loading = false;
  };
}

function check(origin, wait = 400) {
  const d = draft.get(WS);
  if (!d) return;
  const now = signature(d);
  if (now === sig) return;
  sig = now; seq++;                                  // an answer for the older draft is worthless now
  clearTimeout(timer);
  if (!d.form.md.text) {
    seq++; Object.assign(state, { plan: null, error: null, loading: false });
    return tell();
  }
  const other = !!state.plan && !currentPlan() && origin !== "films-raw";      // typing in the raw text keeps the list until the new plan is there
  if (other) state.plan = null;
  if (other || !state.loading) { state.loading = true; tell(); }
  timer = setTimeout(load, wait);
}

export function refreshPlan() { clearTimeout(timer); return load(); }

async function load() {
  const d = draft.get(WS), mine = ++seq, text = d.form.md.text;
  state.loading = true;
  try {
    const plan = await post("/api/md/plan", { text, draft: d }, { timeout: PLAN_MS });
    if (mine !== seq) return;
    Object.assign(state, { plan, error: null, loading: false, text });
  } catch (e) {
    if (mine !== seq) return;
    Object.assign(state, { error: e, loading: false });
  }
  tell();
}

/** Text of block n as it will be sent. */
export function promptOf(d, block) {
  const own = d.form.md.edits && d.form.md.edits[String(block.n)];
  return own === undefined || own === null || !String(own).trim() ? block.prompt : own;
}
export const isEdited = (d, n) => { const own = d.form.md.edits && d.form.md.edits[String(n)]; return !!(own && String(own).trim()); };

/** Write a changed document. blocks still carry their old numbers. Calls run one after another. */
export function commit(header, blocks, meta = {}) {
  const run = async () => {
    const d = draft.get(WS), base = state.plan ? state.plan.doc : newDoc();
    const next = renumber(blocks, d.form.md.edits, d.film.picks);
    const doc = { ...clone(base), ...meta, header, blocks: next.blocks, errors: [], warnings: [] };
    state.writing = true;
    try {
      const { text } = await post("/api/md/write", { doc });
      state.text = text;
      put(text, { edits: next.edits, picks: next.picks });
      if (state.plan) state.plan = { ...state.plan, doc };
    } finally { state.writing = false; }
    tell();
    return doc;
  };
  const p = queue.then(run, run);
  queue = p.catch(() => {});
  return p;
}

function put(text, { edits, picks, name, stamp } = {}) {
  draft.edit(WS, (set) => {
    if (name !== undefined) set("form.md.name", name);
    if (edits) set("form.md.edits", edits);
    if (picks !== undefined) set("film.picks", picks);
    if (stamp !== undefined) set("stamp", stamp);
    set("form.md.text", text);
  }, "films");
}

/** An editor hands in a function that writes what waits for its timer; it resolves to false when that failed. */
const waiting = new Set();
export function onSettle(fn) { waiting.add(fn); return () => waiting.delete(fn); }
/** Everything typed so far is in the md. False: something could not be written (the user was told). */
export async function settle() {
  let ok = true;
  for (const fn of [...waiting]) if ((await fn()) === false) ok = false;
  await queue;
  return ok;
}

export function setEdit(n, text) {
  const edits = { ...(draft.get(WS).form.md.edits || {}) };
  const block = state.plan && state.plan.doc.blocks.find((b) => b.n === n);
  if (text === null || !String(text).trim() || (block && text === block.prompt)) delete edits[String(n)];
  else edits[String(n)] = text;
  draft.patch(WS, "form.md.edits", edits, "films");
}

/** Put all changed prompts into the md itself. */
export async function foldEdits() {
  const d = draft.get(WS), doc = state.plan.doc;
  const blocks = doc.blocks.map((b) => (isEdited(d, b.n) ? { ...b, prompt: d.form.md.edits[String(b.n)], merged: true } : b));
  await commit(doc.header, blocks);
}

/** Load a text into the workspace. Returns true when it is the md now. */
export async function loadText(raw, name, { quiet = false } = {}) {
  const text = String(raw || "").replace(/^\uFEFF/, "");
  if (new Blob([text]).size > MAX_BYTES) { toast(t("films.md.too_big"), { kind: "error" }); return false; }
  if (!MARK.test(text)) {
    await ask({ title: t("films.md.no_mark"), body: t("films.md.no_mark_body"), buttons: [{ id: "ok", label: t("films.understood"), kind: "primary" }] });
    return false;
  }
  const d = draft.get(WS), lf = (s) => String(s || "").replace(/\r\n/g, "\n");
  if (lf(d.form.md.text) === lf(text)) { toast(t("films.md.same"), { kind: "info" }); return true; }
  if (d.form.md.text && !quiet && !(await confirmReplace())) return false;
  put(text, { edits: {}, picks: null, name: name || "", stamp: null });
  preselect = true;
  return true;
}
let preselect = false;

/** After a new md: a header with @mode swap means 人物替換. */
export function takePreselect() {
  if (!preselect || !state.plan || state.loading) return "";
  preselect = false;
  return state.plan.doc.header.mode === "swap" ? "replace" : "";
}

export async function confirmReplace() {
  const d = draft.get(WS);
  if (!d.form.md.text) return true;
  const changed = Object.keys(d.form.md.edits || {}).length;
  const a = await ask({ title: t("films.md.replace_q"), body: t(changed ? "films.md.replace_body_n" : "films.md.replace_body", { n: changed, name: d.form.md.name || t("films.md.unnamed") }),
    buttons: [{ id: "no", label: t("films.cancel"), kind: "ghost" }, { id: "yes", label: t("films.md.replace_yes"), kind: "primary" }] });
  return !!a && a.id === "yes";
}

export async function readFile(file) {
  if (!/\.(md|markdown|txt)$/i.test(file.name)) { toast(t("films.md.bad_type"), { kind: "error" }); return false; }
  if (file.size > MAX_BYTES) { toast(t("films.md.too_big"), { kind: "error" }); return false; }
  let text;
  try { text = new TextDecoder("utf-8", { fatal: true }).decode(await file.arrayBuffer()); }
  catch { toast(t("films.md.not_utf8"), { kind: "error" }); return false; }
  return loadText(text, file.name);
}

export async function createNew(aspect) {
  if (!(await confirmReplace())) return false;
  const { text } = await post("/api/md/write", { doc: newDoc(aspect) });
  put(text, { edits: {}, picks: null, name: "", stamp: null });
  return true;
}

/** Leave the md; render mode and join stay as they are. */
export async function leave() {
  const a = await ask({ title: t("films.md.leave_q"), body: t("films.md.leave_body"),
    buttons: [{ id: "no", label: t("films.cancel"), kind: "ghost" }, { id: "yes", label: t("films.md.leave"), kind: "danger" }] });
  if (!a || a.id !== "yes") return false;
  put("", { edits: {}, picks: null, name: "", stamp: null });
  return true;
}

/** Download the md; changed prompts are written into the file. */
export async function exportMd() {
  if (!(await settle())) return;
  const d = draft.get(WS);
  let text = d.form.md.text;
  try {
    if (Object.keys(d.form.md.edits || {}).length && state.plan) {
      const doc = clone(state.plan.doc);
      for (const b of doc.blocks) b.prompt = promptOf(d, b);
      ({ text } = await post("/api/md/write", { doc }));
    }
    const base = (d.form.md.name || (state.plan && state.plan.doc.title) || "storyboard").replace(/\.(md|markdown|txt)$/i, "").replace(/[\\/:*?"<>|]/g, "-");
    download(base + ".md", text);
  } catch (e) { toast(errText(e), { kind: "error" }); }
}

/** Set @segment in the given blocks (action "segment" of the long_pass issue). */
export async function setSegment(numbers, segment) {
  if (!currentPlan()) {
    const d = draft.get(WS), text = d.form.md.text;
    Object.assign(state, { plan: await post("/api/md/plan", { text, draft: d }, { timeout: PLAN_MS }), text });
  }
  const doc = state.plan.doc;
  await commit(doc.header, doc.blocks.map((b) => (numbers.includes(b.n) ? { ...b, segment } : b)));
}
