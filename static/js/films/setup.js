// Side column shared by the film views: mode, cards, model, settings.
import { t } from "../core/i18n.js";
import * as draft from "../core/draft.js";
import { mountCards } from "../gen/cards.js";
import { mountControls } from "../gen/controls.js";
import { mountModels, mountLoras } from "../shell/modelbar.js";
import { E, fld, seg, scope } from "./util.js";

/** 多圖參考 / 人物替換; another mode is only shown while the draft really has it (t2v film without pictures, fl import). */
export function mountMode(el, { ws, base = ["multi", "replace"] }) {
  const s = scope();
  let now = "";
  let ctl = null;
  function draw() {
    const mode = draft.get(ws).form.mode;
    const list = base.includes(mode) ? base : [...base, mode];
    if (list.join() !== now) {
      now = list.join();
      ctl = seg(list.map((m) => [m, t(`films.mode.${m}`)]), mode, (v) => draft.patch(ws, "form.mode", v, "films"), { label: t("films.mode.title"), small: false });
      el.replaceChildren(fld(t("films.mode.title"), ctl.el, { field: "form.mode" }));
    }
    ctl.set(mode);
  }
  s.add(draft.on(ws, draw));
  draw();
  return { unmount() { s.end(); el.replaceChildren(); } };
}

export function panel(title, text, ...kids) {
  return E("section", { class: "panel" }, title ? E("h3", { text: title }) : null, text ? E("p", { class: "ph", text }) : null, kids);
}

/** Model, LoRA and settings panels for a workspace. */
export function mountSettings(el, { ws, groups = ["common", "sampling", "output", "advanced", "face"], fold = false }) {
  const s = scope();
  const box = () => E("div");
  const m = box(), l = box(), c = box();
  if (fold) {
    el.append(E("details", { class: "panel fm-fold" }, E("summary", { text: t("films.set.models") }), m, l), E("details", { class: "panel fm-fold" }, E("summary", { text: t("films.set.controls") }), c));
  } else el.append(panel(t("films.set.models"), "", m, l), panel(t("films.set.controls"), "", c));
  s.add(mountModels(m, { ws }));
  s.add(mountLoras(l, { ws }));
  s.add(mountControls(c, { ws, groups }));
  return { unmount() { s.end(); el.replaceChildren(); } };
}

export function mountMedia(el, opt) { return mountCards(el, opt); }

/** Opens every closed <details> around the control of a field. */
export function reveal(root, field) {
  let name = String(field || "");
  while (name) {
    const hit = root.querySelector(`[data-field="${CSS.escape(name)}"]`);
    if (hit) { for (let p = hit.parentElement; p && p !== root; p = p.parentElement) if (p.tagName === "DETAILS") p.open = true; return true; }
    if (!name.includes(".")) return false;
    name = name.slice(0, name.lastIndexOf("."));
  }
  return false;
}
