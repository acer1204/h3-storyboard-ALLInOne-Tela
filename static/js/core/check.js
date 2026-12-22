// Preflight results per workspace. The page calculates nothing itself: numbers, effective preset,
// locked fields and problems come from here.
import * as api from "./api.js";
import * as store from "./store.js";
import * as draft from "./draft.js";

const WAIT = 400;
const slots = Object.fromEntries(draft.WS.map((ws) => [ws, { result: null, error: null, watchers: 0, timer: 0, ctl: null, run: 0, busy: false, fns: new Set() }]));

/** Last Preflight, null before the first answer. */
export function get(ws) {
  return slots[ws].result;
}

/** {busy, error}: error is the ApiError of the last try, null when it went well. */
export function state(ws) {
  return { busy: slots[ws].busy, error: slots[ws].error };
}

/** fn(preflight|null) after each answer and each failure. */
export function on(ws, fn) {
  slots[ws].fns.add(fn);
  return () => slots[ws].fns.delete(fn);
}

function tell(ws) {
  for (const fn of [...slots[ws].fns]) { try { fn(slots[ws].result); } catch (err) { console.error(err); } }
}

async function check(ws, fill) {
  const s = slots[ws];
  clearTimeout(s.timer);
  s.timer = 0;
  const body = draft.get(ws);
  if (!body) return null;
  s.ctl?.abort();
  const ctl = new AbortController();
  s.ctl = ctl;
  const run = ++s.run;
  s.busy = true;
  try {
    const result = await api.post("/api/preflight", { draft: body, fill: !!fill }, { signal: ctl.signal });
    if (run === s.run) { s.result = result; s.error = null; s.busy = false; tell(ws); }
    return result;
  } catch (err) {
    if (run === s.run) { s.error = err; s.busy = false; tell(ws); }
    throw err;
  }
}

/** Checks at once. fill: prompt_final is filled too. Rejects with an ApiError. */
export async function now(ws, { fill = false } = {}) {
  for (;;) {
    try { return await check(ws, fill); } catch (err) {
      // a newer change has replaced this request: the caller wants the result of the newest draft
      if (err.code !== "aborted") throw err;
    }
  }
}

function plan(ws, ms = WAIT) {
  const s = slots[ws];
  if (!s.watchers) return;
  clearTimeout(s.timer);
  s.timer = setTimeout(() => { check(ws, false).catch(() => {}); }, ms);
}

/** Keeps the result of ws up to date while a view shows it. Returns unwatch(). */
export function watch(ws) {
  const s = slots[ws];
  s.watchers++;
  plan(ws, s.result ? WAIT : 0);
  let live = true;
  return () => {
    if (!live) return;
    live = false;
    s.watchers--;
    if (!s.watchers) clearTimeout(s.timer);
  };
}

for (const ws of draft.WS) draft.on(ws, () => plan(ws));

// other things a check depends on: lists, settings (recipes) and the state of ComfyUI and the engine
const planAll = (ms) => draft.WS.forEach((ws) => plan(ws, ms));
let last = "";
store.on("status", (st) => {
  const now_ = JSON.stringify([st?.comfy?.online, st?.plugin?.ok, ["missing", "unknown"].includes(st?.tela?.state), st?.roots]);
  if (now_ !== last) { last = now_; planAll(WAIT); }
});
for (const key of ["catalog", "loras", "settings"]) store.on(key, () => planAll(WAIT));
store.on("online", (up) => { if (up) planAll(WAIT); });
