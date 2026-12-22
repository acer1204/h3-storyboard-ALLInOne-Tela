// Side bar, phone bar and the message strip above the view.
import { h, clear, keyed } from "../core/dom.js";
import { icon } from "../core/icons.js";
import { t } from "../core/i18n.js";
import * as api from "../core/api.js";
import * as store from "../core/store.js";
import { current, go } from "../core/router.js";
import { sheet } from "../core/ui.js";
import { themeSwitch } from "./theme.js";
import * as local from "./local.js";

export const NAV = [
  { sec: "make", items: [
    { path: "gen/multi", icon: "grid", label: "multi" }, { path: "gen/replace", icon: "swap", label: "replace" },
    { path: "gen/fl", icon: "frames", label: "fl" }, { path: "gen/t2v", icon: "text", label: "t2v" }] },
  { sec: "film", items: [
    { path: "story", icon: "story", label: "story" }, { path: "rfilm", icon: "person", label: "rfilm" },
    { path: "md", icon: "md", label: "md" }, { path: "packs", icon: "pack", label: "packs" }] },
  { sec: "records", items: [
    { path: "jobs", icon: "queue", label: "jobs" }, { path: "history", icon: "history", label: "history" },
    { path: "library", icon: "media", label: "library" }, { path: "experience", icon: "learn", label: "experience" }] },
  { sec: "system", items: [
    { path: "models", icon: "model", label: "models" }, { path: "engine", icon: "engine", label: "engine" },
    { path: "settings", icon: "settings", label: "settings" }, { path: "about", icon: "about", label: "about" }] },
];
const PHONE = [
  { id: "gen", icon: "grid", label: "make" }, { id: "jobs", path: "jobs", icon: "queue", label: "jobs" },
  { id: "history", path: "history", icon: "history", label: "history" }, { id: "library", path: "library", icon: "media", label: "library" },
  { id: "more", icon: "more", label: "more" }];

export const ACTIVE = new Set(["queued", "preparing", "submitting", "running", "joining"]);

export function titleOf(route) {
  return t(`shell.nav.${route.name === "gen" ? route.sub : route.name}`);
}

const isOn = (path) => {
  const r = current();
  return path.startsWith("gen/") ? r.path === path : r.name === path;
};

/** Counters by path: {"jobs": ["3", busy]} */
function counters() {
  const out = {};
  let active = 0, running = false;
  for (const row of (store.get("jobs") || new Map()).values()) {
    if (!ACTIVE.has(row.state)) continue;
    active++;
    if (row.state !== "queued") running = true;
  }
  if (active) out.jobs = [String(active), running];
  for (const row of (store.get("promptJobs") || new Map()).values()) {
    const path = { story_film: "story", replace_film: "rfilm" }[row.kind];
    if (path && row.state === "needs_input") out[path] = [t("shell.nav.asks"), true];
    else if (path && ["queued", "waiting_gpu", "running"].includes(row.state) && !out[path]) {
      out[path] = [row.total ? `${row.done}/${row.total}` : t("shell.nav.writes"), false];
    }
  }
  if (store.get("update")?.newer) out.about = [t("shell.nav.new"), true];
  return out;
}

/** tips = what the page is for, as a second line; else it is the tooltip. */
function navLink(item, tips) {
  const name = t(`shell.nav.${item.label}`), tip = t(`shell.tip.${item.label}`);
  return h("a", { class: "nav", href: `#/${item.path}`, "data-path": item.path, title: tips ? null : `${name}：${tip}` },
    icon(item.icon), h("span", null, name, tips && h("small", null, tip)), h("span", { class: "cnt" }));
}

function paintLinks(root) {
  const cnt = counters();
  for (const a of root.querySelectorAll(".nav[data-path]")) {
    const { path } = a.dataset;
    const on = isOn(path);
    a.classList.toggle("on", on);
    if (on) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
    const [text, busy] = cnt[path] || ["", false];
    const c = a.querySelector(".cnt");
    if (c.textContent !== text) c.textContent = text;
    a.classList.toggle("busy", busy);
  }
}

// ---------------------------------------------------------------- state lines

const TELA_DOT = { idle: "up", parked: "up", busy: "run", loading: "wait", stopped: "", missing: "down", unknown: "" };

/** [dot, text, page that says more, tooltip] */
function stateLines() {
  const st = store.get("status");
  const up = store.get("online") !== false;
  const lines = [];
  if (!up) lines.push(["down", t("shell.st.server"), "settings/service", t("shell.ban.server")]);
  else if (!st) lines.push(["wait", t("shell.st.checking"), "settings/service"]);
  else if (!st.comfy.online) lines.push(["down", t("shell.st.comfyDown"), "settings/service", t("shell.ban.comfy")]);
  else {
    lines.push(["up", t("shell.st.comfyUp"), "settings/service"]);
    if (!st.plugin.ok) lines.push(["down", t("shell.eng.noPlugin"), "engine", t("shell.ban.plugin")]);
    else {
      const tela = st.tela?.state || "unknown";
      lines.push([TELA_DOT[tela], t(`shell.tela.${tela}`), "engine", t(`shell.telaText.${tela}`)]);
    }
  }
  if ((store.get("unsaved") || []).length) lines.push(["wait", t("shell.st.unsaved"), "", t("shell.st.unsavedText")]);
  return lines;
}

function paintState(box) {
  keyed(box, stateLines(), ([, , path], i) => `${i}${path}`,
    ([, , path]) => h(path ? "a" : "div", { class: "sh-stat", href: path ? `#/${path}` : null }, h("span", { class: "dot" }), h("span")),
    (el, [dot, text, , tip]) => {
      el.title = tip || text;
      el.firstChild.className = `dot ${dot}`;
      if (el.lastChild.textContent !== text) el.lastChild.textContent = text;
    });
}

// ---------------------------------------------------------------- parts

function mountSide(app, side) {
  const setSide = (closed) => {
    app.classList.toggle("collapsed", closed);
    local.set("side", closed ? "1" : null);
    btn.setAttribute("aria-expanded", closed ? "false" : "true");
  };
  const btn = h("button", { class: "iconbtn line", type: "button", title: t("shell.menu"), "aria-label": t("shell.menu"),
    onclick: () => setSide(!app.classList.contains("collapsed")) }, icon("menu", 18));
  const nav = h("nav", { class: "sidenav", "aria-label": t("shell.nav") },
    NAV.map(({ sec, items }) => [h("div", { class: "navsec" }, t(`shell.sec.${sec}`)),
      items.map((item) => navLink(item))]));
  const state = h("div", { class: "sh-rows" });
  side.append(h("div", { class: "sidetop" }, btn, h("div", { class: "brand" }, "H3 Storyboard Tela", h("small", null, t("shell.tagline")))),
    nav, h("div", { class: "sidefoot" }, state, themeSwitch()));
  setSide(local.get("side") === "1");
  return state;
}

/** Everything that has no own place in the phone bar. */
export function openMore() {
  const box = h("div", null);
  const state = h("div", { class: "sh-rows hint" });
  box.append(...NAV.filter((s) => s.sec !== "make").map(({ sec, items }) => h("div", null,
    h("div", { class: "navsec" }, t(`shell.sec.${sec}`)), h("div", { class: "sh-more" }, items.map((i) => navLink(i, true))))));
  box.append(h("div", { class: "row sh-gap" }, themeSwitch(true)), state);
  const paint = () => { paintLinks(box); paintState(state); };
  paint();
  const offs = ["jobs", "promptJobs", "status", "online", "unsaved"].map((k) => store.on(k, paint));
  const dlg = sheet({ title: t("shell.nav.more"), body: box, onClose: () => offs.forEach((off) => off()) });
  box.addEventListener("click", (e) => { if (e.target.closest("a")) dlg.close(); });
}

function mountPhone(bar) {
  bar.setAttribute("aria-label", t("shell.nav"));
  for (const p of PHONE) {
    bar.append(h("button", { class: "nav", type: "button", "data-id": p.id,
      onclick: () => {
        if (p.id === "more") openMore();
        else if (p.id === "gen" && current().name === "gen") window.scrollTo(0, 0);      // never away from what was typed
        else go(p.path || "gen");
      } },
    icon(p.icon), h("span", null, t(`shell.nav.${p.label}`)), h("span", { class: "cnt" })));
  }
}

function paintPhone(bar) {
  const { name } = current();
  const cnt = counters();
  const own = { gen: "gen", jobs: "jobs", history: "history", library: "library" }[name] || "more";
  for (const b of bar.children) {
    const { id } = b.dataset;
    b.classList.toggle("on", id === own);
    if (id === own) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current");
    let text = (cnt[id] || [""])[0];
    if (id === "more" && ["story", "rfilm", "about"].some((k) => cnt[k]?.[1])) text = "1";
    b.lastChild.textContent = text;
  }
}

const versionParts = (v) => (String(v).match(/\d+/g) || []).map(Number);
function older(a, b) {
  const x = versionParts(a), y = versionParts(b);
  for (let i = 0; i < Math.max(x.length, y.length); i++) if ((x[i] || 0) !== (y[i] || 0)) return (x[i] || 0) < (y[i] || 0);
  return false;
}

export const pageVersion = () => document.querySelector("meta[name=h3tela-version]")?.content || "";

function bannerList() {
  const out = [];
  const st = store.get("status");
  const page = pageVersion(), server = store.get("serverVersion") || "";
  if (store.get("online") === false) out.push({ id: "server", bad: true, text: t("shell.ban.server") });
  if (/^v\d/.test(page) && server && page !== server) {
    out.push(older(page, server)
      ? { id: "page", text: t("shell.ban.pageOld", { server }), label: t("shell.reload"), run: () => location.reload() }
      : { id: "page", text: t("shell.ban.serverOld", { page, server }) });
  }
  if (store.get("online") !== false && st) {
    const { name, sub } = current();
    if (!st.comfy.online) {                                  // that page shows the steps itself
      if (name !== "settings" || sub !== "service") out.push({ id: "comfy", text: t("shell.ban.comfy"), label: t("shell.ban.comfyGo"), run: () => go("settings", { sub: "service" }) });
    } else if (!st.plugin.ok) out.push({ id: "plugin", bad: true, text: t("shell.ban.plugin") });
    else if (st.tela?.state === "missing") {
      out.push({ id: "tela", bad: true, text: t("shell.ban.tela"), label: name === "engine" ? "" : t("shell.ban.telaGo"), run: () => go("engine") });
    } else if (store.get("firstRun") && !store.get("jobs")?.size && name === "gen" && sub !== "t2v") {
      out.push({ id: "start", info: true, text: t("shell.ban.start"), label: t("shell.ban.startGo"), run: () => go("gen", "t2v"), close: started });
    }
  }
  return out;
}

const started = () => { local.set("started", "1"); store.set("firstRun", false); };

/** Nothing was ever made here: the way to the simplest page is shown until it is used or closed. */
async function lookForFirstRun() {
  if (local.get("started")) return;
  try {
    if ((await api.get("/api/history?limit=1")).rows.length) started(); else store.set("firstRun", true);
  } catch { /* the hint can wait */ }
}

function paintBanners(box) {
  keyed(box, bannerList(), (b) => `${b.id}|${b.text}|${b.label || ""}`,
    (b) => h("div", { class: `sh-banner${b.bad ? " bad" : b.info ? " info" : ""}`, role: "status" }, icon(b.bad ? "error" : b.info ? "info" : "warn"), h("span", null, b.text),
      b.label && h("button", { class: "btn ghost mini", type: "button", onclick: b.run }, b.label),
      b.close && h("button", { class: "iconbtn", type: "button", title: t("shell.close"), "aria-label": t("shell.close"), onclick: b.close }, icon("close", 14))));
}

/** Builds the frame and keeps it up to date. Returns paint() for route changes. */
export function mountShell() {
  const app = document.getElementById("app");
  const side = clear(document.getElementById("side"));
  const bar = clear(document.getElementById("phonebar"));
  const banners = document.getElementById("banners");
  const state = mountSide(app, side);
  mountPhone(bar);
  const paint = () => {
    const { name, sub } = current();
    if (name === "gen") local.set("view", sub);              // also for the page that was opened first
    paintLinks(side); paintPhone(bar); paintState(state); paintBanners(banners);
  };
  for (const key of ["jobs", "promptJobs", "status", "online", "unsaved", "update", "serverVersion", "firstRun"]) store.on(key, paint);
  paint();
  lookForFirstRun();
  return paint;
}
