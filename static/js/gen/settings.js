// The settings of a workspace in three panels: 影片設定, 模型與 LoRA and 進階設定 with tabs. Used by all pages that make films.
import { h } from "../core/dom.js";
import { t } from "../core/i18n.js";
import * as draft from "../core/draft.js";
import { mountControls } from "./controls.js";
import { activeExtras } from "./extras.js";
import { LS, ensureCss, isRef } from "./util.js";

const MORE = ["sampling", "output", "window", "face", "advanced"];   // tabs of 進階設定
const load = (k) => { try { return localStorage.getItem(LS + k) || ""; } catch { return ""; } };
const keep = (k, v) => { try { localStorage.setItem(LS + k, v); } catch { /* private window */ } };

/** A panel that is closed until somebody needs it; its head says what is set inside. */
export function fold(name, title, ...kids) {
  const note = h("small", { class: "g-foldnote" });
  const box = h("details", { class: "panel g-p g-fold", open: load(`open.${name}`) === "1" }, h("summary", null, h("b", null, title), note), h("div", { class: "g-foldbody" }, ...kids));
  box.addEventListener("toggle", () => keep(`open.${name}`, box.open ? "1" : ""));
  return { box, say: (text) => { if (note.textContent !== text) note.textContent = text; } };
}

/**
 * models(host) and loras(host) mount their parts and may load later. closed: 影片設定 is folded as well.
 * groups: the groups of controls.js this workspace has.
 */
export function mountSettings(el, { ws, groups = ["common", ...MORE], closed = false, models, loras }) {
  ensureCss();
  const parts = [];
  const common = h("div");
  const cf = closed ? fold("common", t("gen.p.common"), common) : null;
  const first = cf ? cf.box : h("section", { class: "panel g-p" }, h("h3", null, t("gen.p.common")), common);
  const m = h("div");
  const l = h("div");
  const mf = fold("models", t("gen.p.models"), h("div", { class: "g-halves" }, m, l));

  const ids = MORE.filter((id) => groups.includes(id));
  const strip = h("div", { class: "tabs", role: "tablist", "aria-label": t("gen.p.more") });
  const ctl = h("div", { class: "g-tabbed" });
  const more = fold("more", t("gen.p.more"), strip, ctl);
  const btns = ids.map((id) => {
    const b = h("button", { type: "button", class: "tab", role: "tab", "data-id": id, onclick: () => { show(id); keep("genTab", id); } }, t(`gen.right.${id}`));
    strip.append(b);
    return b;
  });
  const btn = (id) => btns[ids.indexOf(id)];
  function show(id) {
    ctl.dataset.show = id;
    ids.forEach((x, i) => { btns[i].classList.toggle("on", x === id); btns[i].setAttribute("aria-selected", x === id); btns[i].tabIndex = x === id ? 0 : -1; });
  }
  strip.addEventListener("keydown", (e) => {
    const dir = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
    if (!dir) return;
    const live = ids.filter((id) => !btn(id).hidden);
    const to = btn(live[(live.indexOf(ctl.dataset.show) + dir + live.length) % live.length]);
    to.click();
    to.focus();
  });
  el.append(first, mf.box, more.box);
  parts.push(mountControls(common, { ws, groups: ["common"] }), mountControls(ctl, { ws, groups: ids }), models(m), loras(l));
  show(ids.includes(load("genTab")) ? load("genTab") : ids[0]);

  const heads = () => {
    const d = draft.get(ws);
    if (!d) return;
    const f = d.form;
    const ref = isRef(f.mode);
    const file = (d.models.checkpoint || "").split(/[\\/]/).pop().replace(/\.safetensors$/, "");
    const on = (d.loras || []).filter((r) => r.on).length;
    mf.say([file || t("gen.fold.noModel"), on ? t("gen.fold.loras", { n: on }) : ""].filter(Boolean).join(" · "));
    if (btn("face")) {
      btn("face").hidden = !ref;
      if (!ref && ctl.dataset.show === "face") show("sampling");
    }
    const n = btn("advanced") ? activeExtras(d).length : 0;
    if (btn("advanced")) btn("advanced").textContent = n ? `${t("gen.right.advanced")} · ${n}` : t("gen.right.advanced");
    const own = ["sampler", "steps", "cfg", "shift_v", "shift_a"].some((k) => f[k] !== "");
    more.say([own ? t("gen.fold.sampling") : "", btn("window") && f.window.on ? t("gen.window.on") : "", btn("face") && ref && f.face.mode === "white" ? t("gen.fold.face") : "",
      n ? t("gen.fold.extras", { n }) : ""].filter(Boolean).join(" · ") || t("gen.fold.default"));
    if (cf) cf.say(t("gen.fold.common"));
  };
  const off = draft.on(ws, heads);
  heads();

  // opens the panel and the tab with a field; core/focus.js then goes to the field itself
  const focus = (e) => {
    if (e.detail?.ws !== ws) return;
    for (let name = String(e.detail.field || ""); name; name = name.includes(".") ? name.slice(0, name.lastIndexOf(".")) : "") {
      const hit = [first, mf.box, more.box].map((x) => x.querySelector(`[data-field="${CSS.escape(name)}"]`)).find(Boolean);
      if (!hit) continue;
      const group = hit.closest(".g-group")?.dataset.group;
      if (ids.includes(group)) show(group);
      const box = hit.closest(".g-fold");
      if (box) box.open = true;
      return;
    }
  };
  window.addEventListener("h3:focus", focus);
  return {
    unmount() {
      window.removeEventListener("h3:focus", focus);
      off();
      parts.forEach((p) => p?.unmount?.());
      [first, mf.box, more.box].forEach((x) => x.remove());
    },
  };
}
