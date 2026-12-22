// Small helpers shared by the prompt modules: buttons, chips, cached server answers.
import { h } from "../core/dom.js";
import { t } from "../core/i18n.js";
import { get } from "../core/api.js";
import { icon } from "../core/icons.js";
import * as store from "../core/store.js";

export const FRAME_MODES = ["fl", "t2v"];
/** With 原片聲音 and no audio card, <Audio 1> stands for the sound of video 1 (the plugin numbers it like that). */
export function withOwnSound(map, audio) {
  const video = map.get("video:1");
  if (audio === "forced" && video && !video.unsent && ![...map.keys()].some((k) => k.startsWith("audio"))) map.set("audio:1", { ...video, desc: t("prompt.tag.ownSound") });
  return map;
}

export const isFrame = (draft) => FRAME_MODES.includes(draft.form.mode);

export function btn(label, run, { ic = "", kind = "ghost", title = "", mini = true, cls = "" } = {}) {
  const b = h("button", { type: "button", class: `btn ${kind} ${mini ? "mini" : ""} ${cls}`.replace(/\s+/g, " ").trim(), title: title || null },
    ic ? icon(ic, 15) : null, h("span", null, label));
  b.addEventListener("click", (e) => run(e, b));
  return b;
}
export const relabel = (b, text) => { b.querySelector("span").textContent = text; };

/** Disable a button and say why; "" enables it. */
export function lock(b, why) {
  b.disabled = !!why;
  if (why) b.title = why; else b.removeAttribute("title");
}

export function sw(checked, label, run, field = "") {
  const box = h("input", { type: "checkbox" });
  box.checked = !!checked;
  box.addEventListener("change", () => run(box.checked));
  const el = h("label", { class: "switch pr-sw" }, box, h("span", null, label));
  if (field) el.dataset.field = field;
  return { el, box, set(v, why = "") { box.checked = !!v; box.disabled = !!why; el.title = why; el.classList.toggle("pr-dim", !!why); } };
}

export function seg(items, value, run, label = "") {
  const el = h("div", { class: "seg sm", role: "group", "aria-label": label || null });
  const all = items.map(([id, text]) => {
    const b = h("button", { type: "button" }, text);
    b.addEventListener("click", () => { set(id); run(id); });
    el.append(b);
    return [id, b];
  });
  function set(v, why = "") {
    for (const [id, b] of all) {
      b.classList.toggle("on", id === v);
      b.setAttribute("aria-pressed", String(id === v));
      b.disabled = !!why;
    }
    el.title = why;
  }
  set(value);
  return { el, set };
}

export function field(label, control, { path = "", hint = "" } = {}) {
  const f = h("div", { class: "fld" }, h("span", { class: "flabel" }, label), control, hint ? h("p", { class: "hint" }, hint) : null);
  if (path) f.dataset.field = path;
  return f;
}

export function select(items, value, run, label) {
  const el = h("select", { class: "inp", "aria-label": label || null });
  for (const [id, text, why] of items) {
    const o = h("option", { value: id }, why ? `${text}（${why}）` : text);
    o.disabled = !!why;
    el.append(o);
  }
  el.value = value;
  el.addEventListener("change", () => run(el.value));
  return el;
}

/** Line of text with a level: ok, warn, err or info. */
export function note(level, ...children) {
  return h("div", { class: `pr-note pr-${level}`, role: level === "err" ? "alert" : null }, ...children);
}

export const errText = (e) => (e && e.message) || t("prompt.err.unknown");

// ---- answers that change rarely ----
const cache = { llm: null, skills: null };
async function cached(key, path, fresh, ms, query = "") {
  const c = cache[key];
  if (!fresh && c && Date.now() - c.ts < ms) return c.data;
  try {
    const data = await get(`${path}${fresh ? query : ""}`);
    cache[key] = { ts: Date.now(), data };
    return data;
  } catch (e) {
    return { error: errText(e), code: e.code || "" };
  }
}
export const llmStatus = (fresh = false) => cached("llm", "/api/llm/status", fresh, 60000, "?fresh=1");
export const skillStatus = (fresh = false) => cached("skills", "/api/skills", fresh, 60000);

/** Why the language model cannot be used now, "" = it can. */
export function llmWhy(s) {
  if (store.get("online") === false) return t("prompt.why.server");
  if (!s) return t("prompt.why.wait");
  if (s.error) return s.error;
  if (!s.configured) return t("prompt.why.unset");
  if (!s.ok) return s.message || t("prompt.why.down");
  if (s.tier === "too_small") return t("prompt.why.small", { n: s.n_ctx || 0 });
  return "";
}
