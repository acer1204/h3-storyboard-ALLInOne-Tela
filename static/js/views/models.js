// Models and LoRA: choice per workspace, must-have set, recipes, extra model files.
import { h, clear, keyed, debounce, fmtBytes, fmtDate, uid } from "../core/dom.js";
import { icon } from "../core/icons.js";
import { t } from "../core/i18n.js";
import { s2t } from "../core/s2t.js";
import { go } from "../core/router.js";
import * as store from "../core/store.js";
import * as draft from "../core/draft.js";
import * as check from "../core/check.js";
import { setSetting } from "../core/settings.js";
import { ask, copy, emptyState, toast } from "../core/ui.js";
import { mountModels, mountLoras } from "../shell/modelbar.js";
import { clampStrength, loraInfo, loraList, loraRows, refreshLists } from "../shell/loras.js";

const TABS = ["use", "recipes", "extras"];
const MAX_MUST = 5, MAX_RECIPES = 20, MAX_IN_RECIPE = 10, MAX_NAME = 40, MAX_WORDS = 500;

/** One line, no double entries (by comma), at most 500 characters. */
export function tidyWords(text) {
  const seen = new Set();
  return String(text || "").replace(/\s+/g, " ").split(/[,，]/).map((w) => w.trim())
    .filter((w) => w && !seen.has(w.toLowerCase()) && seen.add(w.toLowerCase())).join(", ").slice(0, MAX_WORDS);
}

// ---------------------------------------------------------------- tab: models per workspace

function tabUse(el) {
  let ws = "multi", parts = [], unwatch = null;
  const seg = h("div", { class: "seg", role: "radiogroup", "aria-label": t("shell.models.ws") });
  const models = h("div"), loras = h("div");
  const copyAll = h("button", { class: "btn ghost mini", type: "button", onclick: async () => {
    const r = await ask({ title: t("shell.models.all"), body: t("shell.models.allText", { name: t(`shell.ws.${ws}`) }),
      buttons: [{ id: "cancel", label: t("shell.cancel"), kind: "ghost" }, { id: "ok", label: t("shell.models.allOk") }] });
    if (!r) return;
    const from = draft.get(ws).models;
    draft.WS.filter((w) => w !== ws && draft.get(w)).forEach((w) => draft.patch(w, "models", { ...from }, "models"));
    toast(t("shell.models.allDone"), { kind: "ok" });
  } }, icon("copy", 14), t("shell.models.all"));
  const stop = () => { parts.forEach((p) => p.unmount()); parts = []; unwatch?.(); unwatch = null; };
  const show = (id) => {
    stop();
    ws = id;
    [...seg.children].forEach((b) => b.setAttribute("aria-checked", b.dataset.ws === ws ? "true" : "false"));
    unwatch = check.watch(ws);
    parts = [mountModels(models, { ws }), mountLoras(loras, { ws })];
  };
  seg.append(...draft.WS.map((id) => h("button", { type: "button", role: "radio", "data-ws": id, onclick: () => show(id) }, t(`shell.ws.${id}`))));
  el.append(h("div", { class: "row", style: { marginBottom: 16 } }, seg),
    h("div", { class: "sh-two sh-even" },
      h("section", { class: "panel" }, h("h2", null, t("shell.models.title")), h("p", { class: "ph" }, t("shell.models.text")), models, h("div", { class: "row sh-gap" }, copyAll)),
      h("section", { class: "panel" }, h("h2", null, t("shell.lora.title")), h("p", { class: "ph" }, t("shell.models.loraText")), loras)));
  show(ws);
  return stop;
}

// ---------------------------------------------------------------- tab: must-have set and recipes

function wordsField({ get, set, loras }) {
  const input = h("input", { class: "inp", type: "text", maxlength: MAX_WORDS, placeholder: t("shell.trig.placeholder"), autocomplete: "off" });
  const chips = h("div", { class: "row", style: { gap: 6, marginTop: 6 } });
  const warn = h("p", { class: "hint warn", hidden: true }, t("shell.trig.weight"));
  input.addEventListener("input", () => set(input.value));
  input.addEventListener("change", () => { const v = tidyWords(input.value); input.value = v; set(v); });
  const paint = () => {
    if (document.activeElement !== input) input.value = get();
    warn.hidden = !/\([^()]+:\s*[\d.]+\)/.test(get());
    const have = new Set(get().split(/[,，]/).map((w) => w.trim().toLowerCase()));
    const offers = [...new Set(loras().flatMap((name) => loraInfo(name)?.words || []))].filter((w) => !have.has(w.toLowerCase())).slice(0, 14);
    keyed(chips, offers, (w) => w, (w) => h("button", { class: "fchip", type: "button", title: t("shell.trig.add"), onclick: () => { const v = tidyWords(`${get()}, ${w}`); input.value = v; set(v); } }, icon("plus", 12), w));
  };
  return { el: h("div", { class: "fld sh-gap" }, h("label", null, h("span", { class: "flabel" }, t("shell.trig.words")), input), chips, warn), paint };
}

function tabRecipes(el) {
  const settings = () => store.get("settings") || {};
  const recipes = () => settings().lora_recipes || [];
  let target = "must";
  let edit = null, dirty = false;                             // copy of the recipe in the editor
  let must = null;                                            // local copy while a change is on its way

  const saveMust = debounce(() => { const v = must; setSetting("lora_must", v).finally(() => { if (must === v) must = null; paint(); }); }, 600);
  const getMust = () => must || { loras: [], words: "", ...(settings().lora_must || {}) };
  const setMust = (part) => { must = { ...getMust(), ...part }; saveMust(); paint(); };
  const setEdit = (part) => { edit = { ...edit, ...part }; dirty = true; paint(); };

  const setTarget = (id) => { target = id; paint(); };
  const add = (name) => {
    if (target === "recipe" && !edit) { toast(t("shell.recipe.first"), { kind: "warn" }); return; }
    const box = target === "must" ? getMust() : edit;
    const max = target === "must" ? MAX_MUST : MAX_IN_RECIPE;
    if (box.loras.some((l) => l.lora === name)) return;
    if (box.loras.length >= max) { toast(t("shell.lora.max", { n: max }), { kind: "warn" }); return; }
    (target === "must" ? setMust : setEdit)({ loras: [...box.loras, { lora: name, strength: 1 }] });
  };
  const list = loraList({
    item: (l) => {
      const inTarget = (target === "must" ? getMust().loras : edit?.loras || []).some((x) => x.lora === l.name);
      return { used: inTarget, disabled: l.ascii === false, why: l.ascii === false ? t("shell.model.asciiShort") : inTarget ? t("shell.lora.used") : "" };
    },
    pick: (l) => add(l.name),
  });

  const strengths = (rows) => rows.map((r) => ({ lora: r.lora, strength: clampStrength(r.strength) }));
  const mustRows = h("div", { class: "sh-rows" });
  const paintMustRows = loraRows(mustRows, { get: () => getMust().loras, set: (rows) => setMust({ loras: strengths(rows) }) });
  const mustWords = wordsField({ get: () => getMust().words, set: (words) => setMust({ words }), loras: () => getMust().loras.map((l) => l.lora) });
  const mustCount = h("span", { class: "badge b-mut num" });
  const mustNone = h("p", { class: "hint" }, t("shell.must.empty"));
  const targetButton = (id) => h("button", { class: "fchip", type: "button", "data-target": id, onclick: () => setTarget(id) });
  const mustBox = h("section", { class: "sh-target" },
    h("div", { class: "row" }, h("b", null, t("shell.must.title")), mustCount, h("span", { class: "sep" }), targetButton("must")),
    h("p", { class: "hint", style: { margin: "0 0 8px" } }, t("shell.must.text")), mustRows, mustNone, mustWords.el);

  const recRows = h("div", { class: "sh-rows" });
  const paintRecRows = loraRows(recRows, { get: () => edit?.loras || [], set: (rows) => setEdit({ loras: strengths(rows) }) });
  const recWords = wordsField({ get: () => edit?.words || "", set: (words) => setEdit({ words }), loras: () => (edit?.loras || []).map((l) => l.lora) });
  const chips = h("div", { class: "row", style: { gap: 6 } });
  const name = h("input", { class: "inp", type: "text", maxlength: MAX_NAME, autocomplete: "off", oninput: () => setEdit({ name: name.value }) });
  const state = h("span", { class: "hint warn", style: { margin: 0 } });
  const save = h("button", { class: "btn mini", type: "button", onclick: async () => {
    const r = { ...edit, name: edit.name.trim(), words: tidyWords(edit.words) };
    const others = recipes();
    dirty = false;
    edit = r;
    await setSetting("lora_recipes", others.some((x) => x.id === r.id) ? others.map((x) => (x.id === r.id ? r : x)) : [...others, r]);
    toast(t("shell.saved"), { kind: "ok" });
    paint();
  } }, icon("save", 14), t("shell.save"));
  const remove = h("button", { class: "btn ghost mini danger", type: "button", onclick: async () => {
    const r = await ask({ title: t("shell.recipe.delete"), body: t("shell.recipe.deleteText", { name: edit.name }),
      buttons: [{ id: "cancel", label: t("shell.cancel"), kind: "ghost" }, { id: "ok", label: t("shell.delete"), kind: "danger" }] });
    if (!r) return;
    const { id } = edit;
    edit = null;
    dirty = false;
    await setSetting("lora_recipes", recipes().filter((x) => x.id !== id));
    draft.WS.forEach((ws) => { if (draft.get(ws)?.recipe === id) draft.patch(ws, "recipe", "", "loras"); });
    paint();
  } }, icon("trash", 14), t("shell.delete"));
  const editor = h("div", { class: "sh-gap" },
    h("div", { class: "fld" }, h("label", null, h("span", { class: "flabel" }, t("shell.recipe.name")), name)),
    h("div", { class: "sh-gap" }, recRows), recWords.el, h("div", { class: "row sh-gap" }, save, remove, state));
  const recNone = h("p", { class: "hint" });
  const recBox = h("section", { class: "sh-target" },
    h("div", { class: "row" }, h("b", null, t("shell.recipe.title")), h("span", { class: "sep" }), targetButton("recipe")),
    h("p", { class: "hint", style: { margin: "0 0 8px" } }, t("shell.recipe.text")), chips, recNone, editor);

  const leave = async () => {
    if (!dirty) return true;
    const r = await ask({ title: t("shell.recipe.unsaved"), body: t("shell.recipe.unsavedText", { name: edit.name || t("shell.recipe.noName") }),
      buttons: [{ id: "cancel", label: t("shell.cancel"), kind: "ghost" }, { id: "drop", label: t("shell.discard"), kind: "danger" }] });
    if (r) dirty = false;
    return !!r;
  };
  const open = async (r) => {
    if (!(await leave())) return;
    edit = { words: "", ...r, loras: [...(r.loras || [])] };
    dirty = false;
    target = "recipe";
    paint();
  };

  function paint() {
    const m = getMust();
    mustBox.classList.toggle("on", target === "must");
    recBox.classList.toggle("on", target === "recipe");
    for (const b of el.querySelectorAll("[data-target]")) {
      const on = b.dataset.target === target;
      b.classList.toggle("on", on);
      b.setAttribute("aria-pressed", on ? "true" : "false");
      b.textContent = t(on ? "shell.target.on" : "shell.target.off");
    }
    mustCount.textContent = `${m.loras.length} / ${MAX_MUST}`;
    mustNone.hidden = m.loras.length > 0;
    paintMustRows();
    mustWords.paint();
    const all = recipes();
    const shown = edit && !all.some((r) => r.id === edit.id) ? [...all, edit] : all;
    keyed(chips, [...shown, null], (r) => r?.id || "+", (r) => (r
      ? h("button", { class: "fchip", type: "button", onclick: () => { if (edit?.id !== r.id) { const now = recipes().find((x) => x.id === r.id); if (now) open(now); } } })
      : h("button", { class: "fchip", type: "button", onclick: () => open({ id: uid().slice(0, 16), name: "", loras: [], words: "" }) }, icon("plus", 12), t("shell.recipe.new"))),
    (b, r) => {
      if (!r) { b.disabled = all.length >= MAX_RECIPES; b.title = b.disabled ? t("shell.recipe.max", { n: MAX_RECIPES }) : ""; return; }
      const own = edit?.id === r.id;
      b.textContent = `${(own ? edit.name : r.name) || t("shell.recipe.noName")}${own && dirty ? " *" : ""}`;
      b.classList.toggle("on", own);
      b.setAttribute("aria-pressed", own ? "true" : "false");
    });
    editor.hidden = !edit;
    recNone.hidden = !!edit;
    recNone.textContent = all.length ? t("shell.recipe.pick") : t("shell.recipe.empty");
    if (edit) {
      if (document.activeElement !== name) name.value = edit.name;
      paintRecRows();
      recWords.paint();
      const why = !edit.name.trim() ? t("shell.recipe.needName") : !edit.loras.length && !edit.words.trim() ? t("shell.recipe.needRow") : "";
      save.disabled = !dirty || !!why;
      state.textContent = why || (dirty ? t("shell.unsavedMark") : "");
      remove.hidden = !all.some((r) => r.id === edit.id);
    }
    list.paint();
  }
  const details = h("p", { class: "hint", hidden: true }, t("shell.lora.noDetails"));
  el.append(h("div", { class: "sh-two" },
    h("section", { class: "panel" }, h("h2", null, t("shell.lora.list")), h("p", { class: "ph" }, t("shell.lora.listText")), list.el, details),
    h("section", { class: "panel" }, mustBox, recBox)));
  const paintDetails = () => { details.hidden = store.get("loraDetails") !== false || !store.get("loras"); };
  const offs = [store.on("settings", () => { if (edit && !dirty) { const now = recipes().find((r) => r.id === edit.id); if (now) edit = { words: "", ...now }; } paint(); }), store.on("loras", () => { paint(); paintDetails(); })];
  paint();
  paintDetails();
  const stop = () => { saveMust.flush(); list.off(); offs.forEach((f) => f()); };
  stop.leave = leave;
  return stop;
}

// ---------------------------------------------------------------- tab: extra files

function tabExtras(el) {
  const box = h("div");
  el.append(box);
  const badge = (ok) => h("span", { class: `badge ${ok ? "b-ok" : "b-mut"}` }, t(ok ? "shell.extra.there" : "shell.extra.missing"));
  const table = (rows) => h("table", { class: "sh-table" }, h("tbody", null, rows));
  const panel = (title, text, content) => h("section", { class: "panel" }, h("h2", null, title), h("p", { class: "ph" }, text), content);
  const paint = () => {
    const all = store.get("catalog");
    const err = (store.get("loadErrors") || {}).catalog;
    const c = all?.catalog;
    if (!c) {
      clear(box).append(h("div", { class: "panel" }, err ? emptyState({ kind: "error", title: t("shell.lists.failedTitle"), text: err.message })
        : all ? emptyState({ icon: "model", title: t("shell.extra.noCatalog"), text: t("shell.extra.noCatalogText") })
          : emptyState({ kind: "loading", text: t("shell.loading") })));
      return;
    }
    const files = (list) => (list?.length ? table(list.map((f) => h("tr", null, h("td", null, f.name || f.file, h("div", { class: "hint mono", style: { margin: 0 } }, f.file)), h("td", { class: "num", style: { textAlign: "right", whiteSpace: "nowrap" } }, f.mb ? fmtBytes(f.mb * 1048576) : ""))))
      : h("p", { class: "hint" }, t("shell.extra.none")));
    const presets = Object.entries(c.preset_loras || {});
    clear(box).append(
      h("p", { class: "hint", style: { margin: "0 0 14px" } }, t("shell.models.extrasText")),
      panel(t("shell.extra.presets"), t("shell.extra.presetsText"), presets.length ? table(presets.map(([want, found]) => h("tr", null,
        h("td", { class: "mono", style: { fontSize: 12 } }, want, found && found !== want ? h("div", { class: "hint", style: { margin: 0 } }, t("shell.extra.found", { name: found })) : null),
        h("td", { style: { textAlign: "right", whiteSpace: "nowrap" } }, badge(!!found), !found && h("button", { class: "iconbtn", type: "button", title: t("shell.copyName"), "aria-label": t("shell.copyName"), onclick: async () => toast((await copy(want)) ? t("shell.copied") : t("shell.copyFailed")) }, icon("copy", 14)))))) : h("p", { class: "hint" }, t("shell.extra.none"))),
      panel(t("shell.extra.cn"), t("shell.extra.cnText"), files(c.controlnets)),
      panel(t("shell.extra.latent"), t("shell.extra.latentText"), files(c.latent_upscalers)),
      panel(t("shell.extra.pixel"), t("shell.extra.pixelText"), table(Object.entries(c.upscalers || {}).map(([id, ok]) => h("tr", null, h("td", null, s2t(c.upscaler_names?.[id] || id)), h("td", { style: { textAlign: "right" } }, badge(ok)))))),
      panel("RefMod", t("shell.extra.refmodText"), files(c.refmods)),
      panel("Dial", t("shell.extra.dialText"), files(c.dials)),
      panel(t("shell.extra.white"), t("shell.extra.whiteText"), c.white ? h("div", { class: "sh-note warn" }, icon("warn", 16), h("span", null, s2t(c.white))) : h("p", { class: "row", style: { margin: 0 } }, badge(true))));
  };
  const offs = [store.on("catalog", paint), store.on("loadErrors", paint)];
  paint();
  return () => offs.forEach((f) => f());
}

// ---------------------------------------------------------------- view

export function mount(el, params) {
  let stop = null, tab = "";
  const time = h("span", { class: "hint", style: { margin: 0 } });
  const again = h("button", { class: "btn ghost mini", type: "button", onclick: () => refreshLists(again) }, icon("refresh", 14), t("shell.lists.refresh"));
  const tabs = h("div", { class: "tabs", role: "tablist" }, TABS.map((id) => h("button", { class: "tab", type: "button", role: "tab", "data-id": id, onclick: () => go("models", id) }, t(`shell.models.tab.${id}`))));
  const body = h("div");
  el.append(h("h1", { class: "vh" }, t("shell.nav.models")), h("p", { class: "vs" }, t("shell.models.sub")),
    h("div", { class: "row", style: { marginBottom: 12 } }, again, time), tabs, body);
  const paintTime = () => {
    const c = store.get("catalog");
    time.textContent = !c ? "" : !c.ts ? t("shell.lists.never") : c.offline ? t("shell.lists.oldTime", { time: fmtDate(c.ts) }) : t("shell.lists.time", { time: fmtDate(c.ts) });
    time.className = `hint${c?.offline ? " warn" : ""}`;
  };
  const off = store.on("catalog", paintTime);
  paintTime();
  const show = async (p) => {
    const next = TABS.includes(p.sub) ? p.sub : "use";
    if (next === tab) return;
    if (stop?.leave && !(await stop.leave())) { go("models", tab); return; }
    stop?.();
    tab = next;
    [...tabs.children].forEach((b) => b.setAttribute("aria-selected", b.dataset.id === tab ? "true" : "false"));
    stop = { use: tabUse, recipes: tabRecipes, extras: tabExtras }[tab](clear(body));
  };
  show(params);
  return { update: show, leave: () => (stop?.leave ? stop.leave() : true), unmount: () => { off(); stop?.(); } };
}
