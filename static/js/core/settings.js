// Shared settings (all devices). Values live in the store key `settings`.
import * as api from "./api.js";
import * as store from "./store.js";
import * as events from "./events.js";
import { ask, toast } from "./ui.js";
import { t } from "./i18n.js";

let rev = 0;
let queue = Promise.resolve();
const waiting = [];                                         // changes that are not saved yet, oldest first

function take(doc) {
  rev = doc.rev;
  const values = { ...(doc.values || {}) };
  for (const c of waiting) {
    Object.assign(values, c.set || {});
    (c.delete || []).forEach((k) => delete values[k]);
  }
  store.set("settings", values);
}

export async function loadSettings() {
  take(await api.get("/api/settings"));
}

events.on("settings", (d) => { if (d.rev > rev && !waiting.length) return loadSettings(); return undefined; });

async function send(change, key) {
  try {
    const answer = await api.patch("/api/settings", { base_rev: rev, set: {}, delete: [], ...change });
    waiting.shift();
    take(answer);
    if ((answer.rejected || []).length) toast(t("shell.set.rejected", { key }), { kind: "warn" });
    return true;
  } catch (err) {
    if (err.code !== "conflict") throw err;
    const now = err.details.current || await api.get("/api/settings");
    rev = now.rev;
    const r = await ask({
      title: t("shell.set.conflict"), body: t("shell.set.conflictText"),
      buttons: [{ id: "theirs", label: t("shell.set.theirs"), kind: "ghost" }, { id: "mine", label: t("shell.set.mine"), kind: "primary" }],
    });
    if (r?.id === "mine") return send(change, key);
    waiting.shift();
    take(now);
    return false;
  }
}

function enqueue(change, key) {
  waiting.push(change);
  const run = queue.then(() => send(change, key));
  queue = run.catch(() => {});
  return run.catch(async (err) => {
    const at = waiting.indexOf(change);
    if (at >= 0) waiting.splice(at, 1);
    toast(t("shell.set.failed", { text: err.message }), { kind: "error" });
    try { await loadSettings(); } catch { /* offline: the next reset loads them */ }
    return false;
  });
}

/** Changes one setting for all devices; the store has the new value at once. Resolves to true when saved. */
export function setSetting(key, value) {
  store.set("settings", { ...(store.get("settings") || {}), [key]: value });
  return enqueue({ set: { [key]: value } }, key);
}

/** Back to the default of the server. */
export function deleteSetting(key) {
  const values = { ...(store.get("settings") || {}) };
  delete values[key];
  store.set("settings", values);
  return enqueue({ delete: [key] }, key);
}
