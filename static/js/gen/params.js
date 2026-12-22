// 參數組: named parameter sets of a workspace (without media, prompt and storyboard).
import { h, uid } from "../core/dom.js";
import { t } from "../core/i18n.js";
import { ask, menu, sheet, toast } from "../core/ui.js";
import { icon } from "../core/icons.js";
import * as draft from "../core/draft.js";
import * as store from "../core/store.js";
import { setSetting } from "../core/settings.js";
import { clone } from "./util.js";

// what belongs to the content and not to the settings
const CONTENT = ["mode", "prompt", "neg", "looks", "md", "first", "last"];
const all = () => store.get("settings")?.param_sets || [];
const defaults = () => store.get("settings")?.param_default || {};

function take(ws) {
  const d = clone(draft.get(ws));
  const form = Object.fromEntries(Object.entries(d.form).filter(([k]) => !CONTENT.includes(k)));
  form.inpaint = { ...form.inpaint, mask: "" };          // points at a card
  if (form.cn.src !== "edges") form.cn = { ...form.cn, src: "edges" };
  return { form, models: d.models, loras: d.loras, recipe: d.recipe || "" };
}

function apply(ws, set) {
  const before = draft.get(ws);
  const mask = before.form.inpaint?.mask || "";
  draft.edit(ws, (put) => {
    for (const [k, v] of Object.entries(set.form || {})) {
      if (CONTENT.includes(k)) continue;
      const old = before.form[k];
      const both = v && old && typeof v === "object" && typeof old === "object" && !Array.isArray(v);
      put(`form.${k}`, both ? { ...old, ...clone(v) } : clone(v));
    }
    if (mask && !set.form?.inpaint?.mask) put("form.inpaint.mask", mask);
    if (set.models) put("models", { ...before.models, ...clone(set.models) });
    if (set.loras) put("loras", clone(set.loras));
    if (set.recipe !== undefined) put("recipe", set.recipe);
  }, "params");
  toast(t("gen.ps.applied", { name: set.name }), { kind: "ok", action: { label: t("gen.undo"), run: () => draft.replace(ws, before, "undo") } });
}

async function saveNew(ws) {
  const a = await ask({ title: t("gen.ps.save"), body: t("gen.ps.saveText"), input: { must: true, label: t("gen.ps.name"), placeholder: t("gen.ps.nameEx") } });
  if (!a) return;
  const name = a.value.trim().slice(0, 60);
  const same = all().find((x) => x.ws === ws && x.name === name);
  if (same) {
    const q = await ask({ title: t("gen.ps.save"), body: t("gen.ps.replace", { name }) });
    if (!q) return;
  }
  const set = { id: same?.id || uid(), name, ws, ...take(ws) };
  const ok = await setSetting("param_sets", [...all().filter((x) => x.id !== set.id), set]);
  if (ok) toast(t("gen.ps.saved", { name }), { kind: "ok" });
}

function manage(ws) {
  const list = h("div", { class: "g-stack" });
  const draw = () => {
    const sets = all().filter((x) => x.ws === ws);
    list.replaceChildren(...(sets.length ? sets.map((x) => {
      const star = defaults()[ws] === x.id;
      const b = (name, label, run, on = false) => h("button", { type: "button", class: `iconbtn${on ? " on" : ""}`, title: label, "aria-label": label, "aria-pressed": name === "star" ? on : null, onclick: async () => { await run(); draw(); } }, icon(name, 16));
      return h("div", { class: "g-psrow" }, h("b", { class: "g-name" }, x.name), star ? h("span", { class: "badge b-mut" }, t("gen.ps.default")) : null,
        b("star", t(star ? "gen.ps.unstar" : "gen.ps.star"), () => { const { [ws]: _old, ...rest } = defaults(); return setSetting("param_default", star ? rest : { ...rest, [ws]: x.id }); }, star),
        b("edit", t("gen.ps.rename"), async () => {
          const a = await ask({ title: t("gen.ps.rename"), input: { value: x.name, must: true, label: t("gen.ps.name") } });
          if (a) await setSetting("param_sets", all().map((y) => (y.id === x.id ? { ...y, name: a.value.trim().slice(0, 60) } : y)));
        }),
        b("trash", t("gen.ps.delete"), async () => {
          const a = await ask({ title: t("gen.ps.delete"), body: t("gen.ps.deleteText", { name: x.name }), buttons: [{ id: "cancel", label: t("gen.cancel"), kind: "ghost" }, { id: "ok", label: t("gen.ps.delete"), kind: "danger" }] });
          if (!a) return;
          await setSetting("param_sets", all().filter((y) => y.id !== x.id));
          if (star) { const { [ws]: _old, ...rest } = defaults(); await setSetting("param_default", rest); }
        }));
    }) : [h("p", { class: "g-note" }, t("gen.ps.none"))]));
  };
  draw();
  sheet({ title: t("gen.ps.manage"), body: h("div", { class: "g-sheet" }, h("p", { class: "g-note" }, t("gen.ps.manageText")), list), buttons: [{ id: "ok", label: t("gen.close"), kind: "ghost" }] });
}

export function openParams(anchor, ws) {
  const sets = all().filter((x) => x.ws === ws);
  menu(anchor, [
    ...sets.map((x) => ({ id: x.id, label: x.name, icon: defaults()[ws] === x.id ? "star" : "sliders", run: () => apply(ws, x) })),
    sets.length ? null : { id: "none", label: t("gen.ps.none"), icon: "sliders", disabled: true, why: "" },
    null,
    { id: "save", label: t("gen.ps.save"), icon: "save", run: () => saveNew(ws) },
    { id: "manage", label: t("gen.ps.manage"), icon: "settings", disabled: !sets.length, why: t("gen.ps.none"), run: () => manage(ws) },
  ]);
}
