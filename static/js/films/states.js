// Which job belongs to the md or pack on screen, and what it says about each block.
import { t } from "../core/i18n.js";
import * as store from "../core/store.js";
import { get } from "../core/api.js";

const ACTIVE = new Set(["queued", "preparing", "submitting", "running", "joining"]);
export const isActive = (row) => !!row && ACTIVE.has(row.state);
const TONE = { queued: "mut", preparing: "run", submitting: "run", running: "run", joining: "run", done: "ok", reused: "ok", error: "err", canceled: "mut" };
export const jobTone = (row) => TONE[row.state] || "mut";

export function jobText(row) {
  return t(`films.job.${row.state}`);
}

const older = new Map();        // rows that are no longer in the queue, from /api/history
const packOf = new Map();       // job id -> pack id, a JobRow does not carry it

/** Films of the history, for filmOf(). */
export async function loadFilms() {
  try { for (const r of (await get("/api/history?ws=md&limit=40")).rows || []) older.set(r.id, r); } catch { /* the queue alone is enough for now */ }
}

const newest = (kind) => {
  const all = new Map(older);
  for (const [id, r] of store.get("jobs") || []) all.set(id, r);
  return [...all.values()].filter((r) => r.kind === kind).sort((a, b) => b.created - a.created);
};

/** Row of the newest film made of the storyboard with this md_key, or null. */
export const filmOf = (key) => (key && newest("md").find((r) => r.md_key === key)) || null;

/**
 * Follows the newest job that matches. kind "md": key is the md_key; kind "pack": key is the pack id.
 * fn(row|null) runs at once and after every change. Returns {key(value), row(), end()}.
 */
export function followJob(kind, fn) {
  let key = "", current = null, asked = "", dead = false;

  function find() {
    if (dead) return;
    let hit = null;
    if (key) {
      for (const r of newest(kind)) {
        if (kind === "md" ? r.md_key === key : packOf.get(r.id) === key) { hit = r; break; }
        if (kind === "pack" && !packOf.has(r.id)) { askPack(r.id); }
      }
    }
    if (hit !== current) { current = hit; fn(hit); }
  }

  async function askPack(id) {
    packOf.set(id, "");
    try {
      const job = await get(`/api/jobs/${id}`);
      packOf.set(id, (job.draft && job.draft.pack && job.draft.pack.id) || "-");
    } catch { packOf.set(id, "-"); }
    find();
  }

  async function past() {
    if (!key || asked === key) return;
    asked = key;
    try {
      const { rows: list } = await get(`/api/history?ws=${kind}&limit=40`);
      for (const r of list || []) older.set(r.id, r);
      find();
    } catch { asked = ""; /* the queue alone is enough for now */ }
  }

  const off = store.on("jobs", find);
  return {
    key(value) { value = value || ""; if (value === key) return; key = value; find(); past(); },
    row: () => current,
    end() { dead = true; off(); },
  };
}

/** Map n -> {state, text, tone, detail, part}; state: done run queue error idle. */
export function blockStates(row) {
  const out = new Map();
  if (!row) return out;
  const active = isActive(row), p = row.progress, done = new Set(row.done_blocks || []);
  const now = p && p.block !== null && p.block !== undefined ? p.block : null;
  const failed = row.error && row.error.block;
  for (const n of row.picks || []) {
    let s;
    if (done.has(n)) s = { state: "done", tone: "ok" };
    else if (active && (now === n || (typeof now === "string" && inRange(now, n)))) s = { state: "run", tone: "run", part: p.overall, detail: p.label };
    else if (active) s = { state: "queue", tone: "mut" };
    else if (failed === n || (typeof failed === "string" && inRange(failed, n))) s = { state: "error", tone: "err", detail: row.error.title };
    else s = { state: "idle", tone: "warn" };
    s.text = t(`films.state.${s.state}`);
    out.set(n, s);
  }
  return out;
}

function inRange(text, n) {
  const [a, b] = String(text).split(/[–-]/).map(Number);
  return n >= a && n <= (b || a);
}
