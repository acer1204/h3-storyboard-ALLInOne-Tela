// RefMod 製作: bakes one picture card into a small reference module with the engine's own command.
import { h } from "../core/dom.js";
import { t } from "../core/i18n.js";
import { post, thumbUrl } from "../core/api.js";
import { sheet, toast } from "../core/ui.js";
import * as draft from "../core/draft.js";
import { cardLabel, catalog, ensureCss, errText, filled, isLocal, waitTask } from "./util.js";

const NAME = /^[A-Za-z0-9][A-Za-z0-9_-]{0,59}$/;

export function openRefmod(ws, key = "") {
  ensureCss();
  const d = draft.get(ws);
  const pics = filled(d, ["image"]);
  if (!isLocal() || !pics.length) { toast(t(isLocal() ? "gen.rm.needPicture" : "gen.rm.local"), { kind: "warn" }); return; }
  let from = pics.includes(key) ? key : pics[0];
  let task = null;
  const stop = new AbortController();

  const thumbs = h("div", { class: "g-pickrow", role: "radiogroup", "aria-label": t("gen.rm.picture") }, ...pics.map((k) => {
    const x = h("button", { type: "button", role: "radio", class: "g-pick", "aria-label": `${cardLabel(k)} ${d.cards[k].name}` }, h("img", { src: thumbUrl(d.cards[k].file, 160), alt: "" }), h("span", null, cardLabel(k)));
    x.addEventListener("click", () => { from = k; show(); });
    x.dataset.key = k;
    return x;
  }));
  const name = h("input", { class: "inp", type: "text", maxlength: 60, spellcheck: false, autocapitalize: "off", placeholder: "hero_a", "aria-label": t("gen.rm.name") });
  const label = h("input", { class: "inp", type: "text", maxlength: 60, "aria-label": t("gen.rm.label") });
  const size = h("select", { class: "inp", "aria-label": t("gen.rm.size") }, ...["0.5mp", "1.0mp", "1.5mp"].map((s) => h("option", { value: s }, t(`gen.rm.${s.replace(".", "")}`))));
  size.value = "1.0mp";
  const nameNote = h("p", { class: "g-note" });
  const state = h("p", { class: "g-note", hidden: true, role: "status" });
  const bar = h("div", { class: "bar", hidden: true }, h("i"));
  const fld = (l, x, ...more) => h("div", { class: "fld" }, h("span", { class: "flabel" }, l), x, ...more);

  const taken = () => (catalog()?.refmods || []).some((x) => x.file.toLowerCase() === `refmods/${name.value}.safetensors`.toLowerCase());
  function show() {
    for (const x of thumbs.children) { const on = x.dataset.key === from; x.classList.toggle("on", on); x.setAttribute("aria-checked", on); }
    const v = name.value;
    const bad = v && !NAME.test(v);
    name.classList.toggle("bad", !!bad || (!!v && taken()));
    nameNote.textContent = bad ? t("gen.rm.badName") : v && taken() ? t("gen.rm.taken") : t("gen.rm.nameNote");
    nameNote.classList.toggle("why", !!bad || (!!v && taken()));
    go.disabled = !NAME.test(v) || taken() || !!task;
  }
  name.addEventListener("input", show);

  const s = sheet({
    title: t("gen.rm.make"),
    body: h("div", { class: "g-sheet" }, h("p", { class: "g-note" }, t("gen.rm.intro")), fld(t("gen.rm.picture"), thumbs), fld(t("gen.rm.name"), name, nameNote),
      fld(t("gen.rm.label"), label, h("p", { class: "g-note" }, t("gen.rm.labelNote"))), fld(t("gen.rm.size"), size), bar, state),
    buttons: [{ id: "cancel", label: t("gen.close"), kind: "ghost" }, { id: "go", label: t("gen.rm.start"), kind: "primary", run: () => bake() }],
    onClose: () => { if (task) toast(t("gen.rm.background"), { kind: "info" }); },
  });
  const go = s.el.querySelector('[data-id="go"]') || [...s.el.querySelectorAll("button")].pop();
  show();

  async function bake() {
    const file = d.cards[from].file;
    const id = name.value;
    state.hidden = bar.hidden = false;
    state.classList.remove("why");
    state.textContent = t("gen.rm.running");
    try {
      const a = await post("/api/refmod", { file, name: id, label: label.value.trim(), size: size.value });
      task = typeof a.task === "string" ? { id: a.task } : a.task;
      const r = await waitTask(task, { signal: stop.signal, onProgress: (x) => { bar.firstChild.style.width = `${Math.round((x.done || 0) * 100)}%`; } });
      task = null;
      const add = { file: r.file, name: r.name, strength: 1, copies: 1 };
      toast(t("gen.rm.done", { name: r.name }), {
        kind: "ok", ms: 12000,
        action: { label: t("gen.rm.add"), run: () => { const list = draft.get(ws).form.refmods; if (!list.some((x) => x.file === add.file)) draft.patch(ws, "form.refmods", [...list, add], "gen"); } },
      });
      return true;
    } catch (e) {
      task = null;
      bar.hidden = true;
      state.textContent = errText(e);
      state.classList.add("why");
      show();
      return false;
    }
  }
  return s;
}
