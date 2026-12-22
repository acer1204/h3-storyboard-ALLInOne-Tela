// Model choice and LoRA stack of one workspace; embedded in the generate and film views.
import { h, clear } from "../core/dom.js";
import { icon } from "../core/icons.js";
import { t, has } from "../core/i18n.js";
import { go } from "../core/router.js";
import * as store from "../core/store.js";
import * as draft from "../core/draft.js";
import * as check from "../core/check.js";
import { copy, menu, toast } from "../core/ui.js";
import { clampStrength, loraRows, pickLoras, refreshLists, splitName } from "./loras.js";

export const issueText = (issue) => (has(`issue.${issue.code}`) ? t(`issue.${issue.code}`, issue.details) : issue.text);
const nameOf = (x) => (typeof x === "string" ? x : x?.name || "");
const MAX_ROWS = 50;

/** Sets the options of a select only when they changed, so an open list is not disturbed. */
function options(select, groups, value) {
  const sign = JSON.stringify(groups);
  if (select.dataset.sign !== sign) {
    select.dataset.sign = sign;
    clear(select).append(...groups.flatMap(([label, list]) => {
      const opts = list.map(([v, text, disabled]) => h("option", { value: v, disabled: !!disabled }, text));
      return label ? [h("optgroup", { label }, opts)] : opts;
    }));
  }
  if (select.value !== value) select.value = value;
  select.title = value;
}

/** Text and colour below a field from the issues of the last check. */
function showIssues(fld, note, issues, fallback = "") {
  const hard = issues.find((i) => i.level !== "warn");
  const issue = hard || issues[0];
  fld.classList.toggle("bad", !!hard);
  fld.classList.toggle("warn", !hard && !!issue);
  const text = issues.length ? issues.filter((i) => !hard || i.level !== "warn").map(issueText).join("\n") : fallback;
  note.textContent = text;
  note.className = `hint${hard ? " bad" : issue ? " warn" : ""}`;
  note.hidden = !text;
}

/** Main model, text encoder, VAE precision and Spark. Returns {unmount}. */
export function mountModels(el, { ws }) {
  const field = (key, label, control) => {
    const note = h("p", { class: "hint", hidden: true });
    const box = h("div", { class: "fld", "data-field": `models.${key}` }, h("label", null, h("span", { class: "flabel" }, label), control), note);
    return { box, control, note };
  };
  const select = (key) => h("select", { class: "inp", onchange: (e) => draft.patch(ws, `models.${key}`, e.target.value, "models") });
  const main = field("checkpoint", t("shell.model.main"), select("checkpoint"));
  const enc = field("text_encoder", t("shell.model.encoder"), select("text_encoder"));
  const vae = field("vae_encode", t("shell.model.vae"), select("vae_encode"));
  const spark = h("input", { type: "checkbox", onchange: (e) => draft.patch(ws, "models.spark", e.target.checked ? "开" : "关", "models") });
  const again = h("button", { class: "btn ghost mini", type: "button", onclick: () => refreshLists(again) }, icon("refresh", 14), t("shell.lists.refresh"));
  const state = h("p", { class: "hint", hidden: true });
  const more = h("details", { class: "fold" }, h("summary", null, t("shell.model.more")),
    h("div", { class: "sh-models" }, h("p", { class: "hint", style: { margin: 0 } }, t("shell.model.moreHint")), h("div", { class: "sh-modelsub" }, enc.box, vae.box), h("div", { class: "row" }, again)));
  const root = h("div", { class: "sh-models" },
    main.box,
    h("div", null, h("label", { class: "switch", "data-field": "models.spark" }, spark, t("shell.model.spark")), h("p", { class: "hint" }, t("shell.model.sparkHint"))),
    more, state);
  el.append(root);
  const MORE = ["models.text_encoder", "models.vae_encode"];
  const onFocus = (e) => { if (e.detail?.ws === ws && MORE.includes(e.detail.field)) more.open = true; };
  window.addEventListener("h3:focus", onFocus);
  let opened = false;                                        // what is not "auto" or has a problem is in sight; closing it again is up to the user

  const paint = () => {
    const d = draft.get(ws);
    const cat = store.get("catalog");
    const err = (store.get("loadErrors") || {}).catalog;
    state.hidden = !(err || !cat || cat.offline);
    state.className = `hint${err ? " bad" : cat?.offline ? " warn" : ""}`;
    state.textContent = err ? t("shell.lists.failed", { text: err.message }) : !cat ? t("shell.lists.loading") : cat.offline ? t("shell.lists.offline") : "";
    if (!d) return;
    const m = d.models;
    const lists = cat?.models || {};
    const missing = (value, list) => value && list.length && !list.some((x) => nameOf(x) === value);
    const label = (x) => {
      const { base, folder } = splitName(nameOf(x));
      return `${base}${folder ? `（${folder}）` : ""}${x.ascii === false ? ` · ${t("shell.model.asciiShort")}` : ""}`;
    };
    const lead = (value, list) => (missing(value, list) || (value && !list.length) ? [["", [[value, `${splitName(value).base}${list.length ? ` · ${t("shell.model.gone")}` : ""}`]]]] : []);

    const cps = lists.checkpoints || [];
    options(main.control, [
      ["", [["", cps.length || !cat ? t("shell.model.choose") : t("shell.model.none")]]],
      ...lead(m.checkpoint, cps),
      [t("shell.model.h3"), cps.filter((c) => c.group !== "other").map((c) => [c.name, label(c)])],
      [t("shell.model.other"), cps.filter((c) => c.group === "other").map((c) => [c.name, label(c)])],
    ].filter(([, list]) => list.length), m.checkpoint);

    const auto = (list, value) => {
      const names = list.map(nameOf);
      return [...lead(value === "自动" ? "" : value, list), ["", (names.includes("自动") ? list : ["自动", ...list]).map((x) => [nameOf(x), nameOf(x) === "自动" ? t("shell.auto") : label(x)])]];
    };
    options(enc.control, auto(lists.text_encoders || [], m.text_encoder), m.text_encoder);
    options(vae.control, auto(lists.vae_encode?.length ? lists.vae_encode : ["int8", "fp16"], m.vae_encode), m.vae_encode);
    spark.checked = m.spark !== "关";

    const issues = check.get(ws)?.issues || [];
    const of = (key) => issues.filter((i) => i.field === `models.${key}`);
    const cp = cps.find((c) => c.name === m.checkpoint);
    showIssues(main.box, main.note, of("checkpoint"), cp?.ascii === false ? t("shell.model.ascii") : missing(m.checkpoint, cps) ? t("shell.model.goneText") : "");
    showIssues(enc.box, enc.note, of("text_encoder"));
    showIssues(vae.box, vae.note, of("vae_encode"));
    if (!opened && (m.text_encoder !== "自动" || m.vae_encode !== "自动" || (cat && !cps.length) || MORE.some((k) => issues.some((i) => i.field === k)))) more.open = opened = true;
    const locked = check.get(ws)?.effective?.locked || [];
    for (const [key, control] of [["checkpoint", main.control], ["text_encoder", enc.control], ["vae_encode", vae.control], ["spark", spark]]) control.disabled = locked.includes(`models.${key}`);
  };
  const offs = [draft.on(ws, paint), check.on(ws, paint), ...["catalog", "loadErrors"].map((k) => store.on(k, paint))];
  paint();
  return { unmount: () => { offs.forEach((f) => f()); window.removeEventListener("h3:focus", onFocus); root.remove(); } };
}

/** LoRA rows, recipe, must-have set and trigger words. Returns {unmount}. */
export function mountLoras(el, { ws }) {
  const rowsOf = () => draft.get(ws)?.loras || [];
  const setRows = (rows) => draft.patch(ws, "loras", rows, "loras");
  const count = h("span", { class: "badge b-mut num" });
  const add = h("button", { class: "btn ghost mini", type: "button", onclick: async () => {
    const names = await pickLoras({ used: rowsOf().map((r) => r.lora), max: MAX_ROWS });
    if (names.length) setRows([...rowsOf(), ...names.map((lora) => ({ on: true, lora, strength: 1 }))]);
  } }, icon("plus", 14), t("shell.lora.add"));
  const more = h("button", { class: "iconbtn", type: "button", title: t("shell.lora.menu"), "aria-label": t("shell.lora.menu"), "aria-haspopup": "menu", onclick: () => {
    const rows = rowsOf();
    const none = rows.length ? {} : { disabled: true, why: t("shell.lora.noRows") };
    menu(more, [
      { label: t("shell.lora.allOn"), icon: "check", ...none, run: () => setRows(rowsOf().map((r) => ({ ...r, on: true }))) },
      { label: t("shell.lora.allOff"), icon: "minus", ...none, run: () => setRows(rowsOf().map((r) => ({ ...r, on: false }))) },
      { label: t("shell.lora.clear"), icon: "trash", danger: true, ...none, run: () => {
        const before = rowsOf();
        setRows([]);
        toast(t("shell.lora.cleared"), { action: { label: t("shell.undo"), run: () => setRows(before) } });
      } },
      null,
      { label: t("shell.lora.manage"), icon: "model", run: () => go("models") },
    ]);
  } }, icon("dots", 16));
  const box = h("div", { class: "sh-rows" });
  const none = h("p", { class: "hint" }, t("shell.lora.noRowsText"));
  const recipe = h("select", { class: "inp", onchange: (e) => draft.patch(ws, "recipe", e.target.value, "loras") });
  const recipeNote = h("p", { class: "hint", hidden: true });
  const recipeBox = h("div", { class: "fld", "data-field": "recipe" }, h("label", null, h("span", { class: "flabel" }, t("shell.recipe")), recipe), recipeNote);
  const must = h("input", { type: "checkbox", onchange: (e) => draft.patch(ws, "must", e.target.checked, "loras") });
  const mustText = h("span");
  const trig = h("input", { type: "checkbox", onchange: (e) => draft.patch(ws, "triggers", e.target.checked, "loras") });
  const words = h("span", { class: "mono", style: { fontSize: "12px", overflowWrap: "anywhere", flex: 1, minWidth: 0 } });
  const wordsRow = h("div", { class: "sh-note", hidden: true }, icon("key", 15), words,
    h("button", { class: "iconbtn", type: "button", title: t("shell.trig.copy"), "aria-label": t("shell.trig.copy"), onclick: async () => toast((await copy(words.textContent)) ? t("shell.copied") : t("shell.copyFailed"), { kind: "info" }) }, icon("copy", 14)));
  const mustBox = h("label", { class: "switch", "data-field": "must" }, must, mustText);
  const trigBox = h("div", null, h("label", { class: "switch", "data-field": "triggers" }, trig, t("shell.trig.on")), h("p", { class: "hint" }, t("shell.trig.hint")));
  const extra = h("p", { class: "hint", hidden: true });
  const note = h("p", { class: "hint", hidden: true });
  const root = h("div", { class: "sh-rows", "data-field": "loras" },
    h("div", { class: "row sh-head" }, h("span", { class: "flabel", style: { margin: 0 } }, t("shell.lora.title"), count), h("span", { class: "sh-hbtns" }, add, more)),
    box, none, note, recipeBox,
    mustBox, trigBox, wordsRow, extra);
  el.append(root);
  const paintRows = loraRows(box, { get: rowsOf, set: (rows) => setRows(rows.map((r) => ({ ...r, strength: clampStrength(r.strength) }))), toggles: true, field: "loras" });

  const paint = () => {
    const d = draft.get(ws);
    if (!d) return;
    const pf = check.get(ws);
    const issues = pf?.issues || [];
    const rows = d.loras || [];
    count.textContent = `${rows.filter((r) => r.on).length} / ${rows.length}`;
    count.hidden = !rows.length;
    none.hidden = rows.length > 0;
    add.disabled = rows.length >= MAX_ROWS;
    paintRows(issues);
    const general = issues.filter((i) => i.field === "loras");
    showIssues(note, note, general);
    const set = store.get("settings") || {};
    const recipes = set.lora_recipes || [];
    const lost = d.recipe && !recipes.some((r) => r.id === d.recipe);
    options(recipe, [["", [["", t("shell.recipe.none")], ...recipes.map((r) => [r.id, `${r.name}（${(r.loras || []).length}）`]), ...(lost ? [[d.recipe, t("shell.recipe.gone")]] : [])]]], d.recipe);
    showIssues(recipeBox, recipeNote, issues.filter((i) => i.field === "recipe"), lost ? t("shell.recipe.goneText") : "");
    recipeBox.hidden = !recipes.length && !d.recipe;         // nothing to choose yet: "manage" in the menu leads to the page that makes them
    must.checked = !!d.must;
    const mustSet = set.lora_must || {};
    mustText.textContent = t("shell.must.on", { n: (mustSet.loras || []).length });
    mustBox.hidden = !(mustSet.loras || []).length && !mustSet.words;
    trig.checked = !!d.triggers;
    trigBox.hidden = !(d.must && mustSet.words) && !recipes.find((r) => r.id === d.recipe)?.words;
    words.textContent = pf?.triggers || "";
    wordsRow.hidden = !d.triggers || !pf?.triggers;
    const auto = (pf?.loras || []).filter((l) => l.from !== "stack");
    extra.hidden = !auto.length;
    extra.textContent = auto.map((l) => t("shell.lora.from", { from: t(`shell.from.${l.from}`), name: splitName(l.lora).base, s: l.strength })).join("\n");
    extra.style.whiteSpace = "pre-line";
  };
  const offs = [draft.on(ws, paint), check.on(ws, paint), ...["settings", "loras"].map((k) => store.on(k, paint))];
  paint();
  return { unmount: () => { offs.forEach((f) => f()); root.remove(); } };
}
