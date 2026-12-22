// The one polled event feed (docs/ARCHITECTURE.md 6). Keeps the store key `online`.
import * as api from "./api.js";
import * as store from "./store.js";

const listeners = new Map();
const resets = new Set();
let boot = "", since = -1, pollMs = 1000, fails = 0;
let timer = 0, polling = false, again = false, started = false, first = true, slowUntil = 0;

/** on("job", fn(data)) -> off. "*" gets every event as fn(data, type). */
export function on(type, fn) {
  if (!listeners.has(type)) listeners.set(type, new Set());
  listeners.get(type).add(fn);
  return () => listeners.get(type).delete(fn);
}

/** fn runs when events were lost (server restarted, long sleep): load your state again from GET routes. */
export function onReset(fn) {
  resets.add(fn);
  return () => resets.delete(fn);
}

function run(set, ...args) {
  for (const fn of [...(set || [])]) {
    try {
      const r = fn(...args);
      if (r && typeof r.catch === "function") r.catch((err) => console.error(err));
    } catch (err) { console.error(err); }
  }
}

function setOnline(value) {
  if (store.get("online") !== value) store.set("online", value);
}

async function poll() {
  if (polling) { again = true; return; }
  polling = true;
  again = false;
  clearTimeout(timer);
  const initial = first;
  first = false;
  try {
    const q = since < 0 ? "" : `?since=${since}&boot=${encodeURIComponent(boot)}`;
    const d = await api.get(`/api/events${q}`, { timeout: 15000 });
    fails = 0;
    slowUntil = 0;
    boot = d.boot || "";
    since = Number.isFinite(d.seq) ? d.seq : -1;
    pollMs = Math.max(250, d.poll_ms || 1000);
    if (d.version && store.get("serverVersion") !== d.version) store.set("serverVersion", d.version);
    setOnline(true);
    if (d.reset && !initial) run(resets);
    for (const e of d.events || []) {
      run(listeners.get(e.type), e.data, e.type);
      run(listeners.get("*"), e.data, e.type);
    }
  } catch (err) {
    fails++;
    slowUntil = Math.min(10000, 1000 * 2 ** Math.min(fails - 1, 4));
    if (fails >= 2) setOnline(false);
  } finally {
    polling = false;
    schedule();
  }
}

function schedule() {
  clearTimeout(timer);
  let wait = slowUntil || pollMs;
  if (!slowUntil && document.hidden && pollMs > 1000) wait = 10000;
  if (again && !fails) wait = 0;
  timer = setTimeout(poll, wait);
}

/** Polls now. Called after each own change. */
export function poke() {
  if (!started) return;
  if (polling) { again = true; return; }
  clearTimeout(timer);
  timer = setTimeout(poll, 0);
}

/** Starts the feed; resolves when the first poll has an answer or has failed. */
export function start() {
  if (started) return Promise.resolve();
  started = true;
  store.set("online", true);
  api.hooks.after = poke;
  document.addEventListener("visibilitychange", () => { if (!document.hidden) poke(); });
  window.addEventListener("online", poke);
  window.addEventListener("focus", () => { if (fails) poke(); });
  return poll();
}
