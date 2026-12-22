// Start of the page: event feed, shared state, frame, and one view at a time.
import * as api from "./core/api.js";
import * as events from "./core/events.js";
import * as store from "./core/store.js";
import * as draft from "./core/draft.js";
import * as router from "./core/router.js";
import { h } from "./core/dom.js";
import { t } from "./core/i18n.js";
import { emptyState, layerCount, toast } from "./core/ui.js";
import { loadSettings } from "./core/settings.js";
import { mountShell, titleOf } from "./shell/nav.js";

const PRODUCT = "H3 Storyboard Tela";
const FILE = { gen: "generate" };                            // other views have the name of their route
const NEEDS_DRAFTS = new Set(["gen", "story", "rfilm", "md", "packs", "models"]);

// ---------------------------------------------------------------- shared state

const byId = (rows) => new Map((rows || []).map((r) => [r.id, r]));
const without = (obj, key) => { const { [key]: _drop, ...rest } = obj; return rest; };

const loaders = {
  status: async () => store.set("status", await api.get("/api/status")),
  about: async () => store.set("about", await api.get("/api/about")),
  settings: loadSettings,
  catalog: async () => store.set("catalog", await api.get("/api/catalog")),
  loras: async () => {
    const a = await api.get("/api/loras");
    store.set("loraDetails", !!a.details);
    store.set("loras", a.loras || []);
  },
  jobs: async () => {
    const a = await api.get("/api/jobs");
    store.set("order", a.order || []);
    store.set("foreign", a.foreign || 0);
    store.set("jobs", byId(a.rows));
  },
  promptJobs: async () => store.set("promptJobs", byId((await api.get("/api/prompt/jobs")).rows)),
  items: async () => store.set("items", byId(((await api.get("/api/items")).items || []).map((i) => without(i, "draft")))),
  tasks: async () => store.set("tasks", byId((await api.get("/api/tasks")).tasks)),
  drafts: async () => { await draft.load(); store.set("draftsReady", true); },
};
for (const key of ["jobs", "promptJobs", "items", "tasks"]) store.set(key, new Map());
store.set("order", []);
store.set("loadErrors", {});

/** Loads the named parts; a part that fails is kept in `loadErrors` and does not stop the others. */
export async function reload(names = Object.keys(loaders)) {
  await Promise.all(names.map(async (name) => {
    let error = null;
    try { await loaders[name](); } catch (err) { error = err; console.warn(name, err.message); }
    store.update("loadErrors", (e) => ({ ...without(e, name), ...(error ? { [name]: error } : {}) }));
  }));
}

const put = (key, id, value) => store.update(key, (map) => { map.set(id, value); });
const drop = (key, id) => store.update(key, (map) => { map.delete(id); });

events.on("status", (d) => store.set("status", d));
events.on("catalog", () => reload(["catalog", "loras"]));
events.on("job", (row) => (row.in_queue === false ? drop("jobs", row.id) : put("jobs", row.id, row)));
events.on("job_gone", (d) => drop("jobs", d.id));
events.on("progress", (d) => {
  const row = store.get("jobs").get(d.id);
  if (row) put("jobs", d.id, { ...row, progress: d.progress });
});
events.on("order", (d) => store.set("order", d.order || []));
events.on("prompt_job", (row) => put("promptJobs", row.id, row));
events.on("prompt_gone", (d) => drop("promptJobs", d.id));
events.on("item", (item) => put("items", item.id, item));
events.on("item_gone", (d) => drop("items", d.id));
events.on("task", (task) => put("tasks", task.id, task));
events.on("notice", (d) => toast(d.text, { kind: d.level === "error" ? "error" : d.level === "warn" ? "warn" : "info" }));
events.onReset(() => reload());

// ---------------------------------------------------------------- views

const host = document.getElementById("view");
const scrolls = new Map();
let shown = null;                                            // {name, path, view}
let turn = 0;

function showError(err, retry) {
  host.replaceChildren(h("div", { class: "panel view" }, emptyState({
    kind: "error", title: t("shell.view.failed"), text: err?.message || String(err), action: { label: t("shell.retry"), run: retry },
  })));
}

function unmount() {
  if (!shown) return;
  scrolls.set(shown.path, window.scrollY);
  try { (typeof shown.view === "function" ? shown.view : shown.view?.unmount)?.call(shown.view); } catch (err) { console.error(err); }
  shown = null;
}

async function show(route) {
  const mine = ++turn;
  document.title = `${titleOf(route)} · ${PRODUCT}`;
  if (shown && shown.name === route.name && shown.view?.update) {
    if (shown.path !== route.path) scrolls.set(shown.path, window.scrollY);
    try {
      await shown.view.update(route.params);
      if (mine !== turn) return;
      shown.path = route.path;
      if (back) window.scrollTo(0, scrolls.get(route.path) || 0);
      seen();
      store.set("mounted", route.path);
      return;
    } catch (err) { console.error(err); }
  }
  if (shown?.view?.leave && !(await shown.view.leave())) {      // unsaved text: the user stays
    if (mine === turn) router.go(shown.path);
    return;
  }
  if (mine !== turn) return;
  store.set("mounted", "");
  unmount();
  if (NEEDS_DRAFTS.has(route.name) && !store.get("draftsReady")) {
    const err = store.get("loadErrors").drafts;
    if (err) { showError(err, () => { reload(["drafts"]).then(() => show(router.current())); host.replaceChildren(emptyState({ kind: "loading", text: t("shell.loading") })); }); return; }
    host.replaceChildren(emptyState({ kind: "loading", text: t("shell.loading") }));
    return;                                                  // the end of the first load comes back here
  }
  const spinner = setTimeout(() => { if (mine === turn) host.replaceChildren(emptyState({ kind: "loading", text: t("shell.loading") })); }, 250);
  try {
    const file = `./views/${FILE[route.name] || route.name}.js`;
    const mod = await import(failed.has(route.name) ? `${file}?again=${Date.now()}` : file);
    clearTimeout(spinner);
    if (mine !== turn) return;
    const el = h("section", { class: "view", "data-view": route.name });
    host.replaceChildren(el);
    const view = await mod.mount(el, route.params);
    if (mine !== turn) { try { (typeof view === "function" ? view : view?.unmount)?.call(view); } catch (err) { console.error(err); } return; }
    failed.delete(route.name);
    shown = { name: route.name, path: route.path, view };
    window.scrollTo(0, back ? scrolls.get(route.path) || 0 : 0);
    seen();
    store.set("mounted", route.path);
  } catch (err) {
    clearTimeout(spinner);
    console.error(err);
    if (mine !== turn) return;
    failed.add(route.name);                                  // a failed import is remembered by the browser
    showError(err, () => show(router.current()));
  }
}
const failed = new Set();
let back = false;
const seen = () => { back = false; history.replaceState({ seen: true }, ""); };
window.addEventListener("popstate", (e) => { back = e.state?.seen === true; });      // an entry we have shown before

// ---------------------------------------------------------------- keys

document.addEventListener("keydown", (e) => {
  if (e.isComposing || layerCount()) return;
  if (e.key === "Enter" && (e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey) {
    e.preventDefault();
    if (e.repeat) return;
    const at = document.activeElement;
    if (at?.matches?.("input,textarea")) { at.blur(); at.focus({ preventScroll: true }); }      // a field that saves on "change" counts too
    window.dispatchEvent(new CustomEvent("h3:submit"));
  } else if (e.altKey && !e.ctrlKey && !e.metaKey && /^Digit[1-4]$/.test(e.code)) {
    e.preventDefault();
    router.go("gen", router.GEN[Number(e.code.slice(5)) - 1]);
  }
});

// ---------------------------------------------------------------- start

const paintShell = mountShell();
router.on((route, same) => { paintShell(); if (!same || !shown) show(route); });
document.documentElement.dataset.ready = "1";
show(router.current());
await events.start();
await reload();
if (NEEDS_DRAFTS.has(router.current().name) && !shown) show(router.current());

import("./records/notify.js").then((m) => m.initNotify?.()).catch((err) => console.warn("notify", err.message));
setTimeout(() => {
  api.get("/api/about/update").then((u) => store.set("update", u)).catch(() => { /* no network: the About page shows it */ });
}, 4000);
