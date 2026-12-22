// The prompt as one box, or as one box per window. Both edit the same string (form.prompt).
import { h, clear } from "../core/dom.js";
import { t } from "../core/i18n.js";
import { mountEditor } from "./editor.js";
import { splitParts, setPart, removePart, partOffsets } from "./syntax.js";
import { icon } from "../core/icons.js";

const FPS = 24;
const sec = (f) => (f / FPS).toFixed(2);

/** Windows of the present plan, [] when the run is one pass. */
export const windowsOf = (pf) => (pf?.numbers?.windowed ? pf.numbers.windows || [] : []);

/**
 * mountBody(el, {get, set, cards, placeholder, label})
 * get() -> prompt, set(text) stores it. show(view, windows): "raw" or "parts".
 */
export function mountBody(el, { get, set, cards, placeholder, label, onView }) {
  const host = h("div", { "data-field": "form.prompt", class: "pr-body" });
  el.append(host);
  let view = "", eds = [], boxes = [], wins = [], active = null, ph = placeholder;

  function drop() { eds.forEach((e) => e.unmount()); eds = []; boxes = []; active = null; clear(host); }

  function raw() {
    drop();
    view = "raw";
    const ed = mountEditor(host, { value: get(), rows: 7, placeholder: ph, label, cards, keepHeight: true, onInput: set });
    eds = [ed];
    active = ed;
  }

  function addBox(i) {
    const time = h("span", { class: "pr-num" }), extra = h("span", { class: "hint" });
    const kill = h("button", { type: "button", class: "pr-ib", title: t("prompt.win.remove"), "aria-label": t("prompt.win.remove"), onclick: () => { set(removePart(get(), i)); sync(true); } }, icon("trash", 15));
    const box = h("div", { class: "pr-part" }, h("div", { class: "pr-part-h" }, h("b", null, t("prompt.unit.part", { n: i + 1 })), time, extra, h("span", { class: "pr-grow" }), kill));
    host.append(box);
    const ed = mountEditor(box, {
      value: splitParts(get())[i] || "", rows: 4, placeholder: t(i ? "prompt.win.ph" : "prompt.win.phFirst"), label: t("prompt.unit.part", { n: i + 1 }), cards,
      // A separator typed inside a box makes a new box at once.
      onInput: (v) => { set(setPart(get(), i, v)); if (splitParts(v).length > 1) sync(true); }, onFocus: () => { active = ed; },
    });
    eds.push(ed);
    boxes.push({ box, time, extra, kill });
  }

  function heads() {
    const n = splitParts(get()).length;
    boxes.forEach(({ box, time, extra, kill }, i) => {
      const w = wins[i];
      time.textContent = w ? t("prompt.win.time", { a: sec(w.start), b: sec(w.end) }) : "";
      extra.textContent = w ? (i ? t("prompt.win.fresh", { n: sec(w.new_end - w.new_start) }) : "") : t(wins.length ? "prompt.win.noWindow" : "prompt.win.off");
      box.classList.toggle("pr-over", !w && wins.length > 0);
      kill.hidden = n < 2 || i >= n;
    });
  }

  function parts() {
    const want = Math.max(splitParts(get()).length, wins.length, 1);
    if (view !== "parts") { drop(); view = "parts"; }
    while (eds.length > want) {
      const gone = eds.pop();
      if (active === gone) active = null;
      gone.unmount();
      boxes.pop().box.remove();
    }
    while (eds.length < want) addBox(eds.length);
    if (!active) active = eds[0];
    heads();
  }

  /** Bring the boxes up to the text. A field in use keeps its text unless `all`. */
  function sync(all = false) {
    const text = get();
    if (view === "raw") {
      const ed = eds[0];
      if (ed.get() !== text && !ed.composing() && (all || document.activeElement !== ed.input)) ed.set(text);
      return;
    }
    parts();
    const list = splitParts(text);
    eds.forEach((ed, i) => {
      const now = list[i] || "";
      if (ed.get().trim() !== now && !ed.composing() && (all || document.activeElement !== ed.input)) ed.set(now);
    });
  }
  host.addEventListener("focusout", () => setTimeout(() => { if (eds.length && !host.contains(document.activeElement)) { sync(); onView?.(); } }, 0));

  return {
    el: host,
    view: () => view,
    busy: () => host.contains(document.activeElement),
    show(next, windows) {
      wins = windows;
      if (next === "raw") { if (view !== "raw") raw(); }
      else parts();
      sync();
    },
    sync,
    editor: () => active || eds[0],
    refresh() { eds.forEach((e) => e.refresh()); },
    placeholder(text) { ph = text; if (view === "raw") eds[0].input.placeholder = text; },
    /** Show line n of part i. */
    line(i, n) {
      if (view === "parts") { eds[i]?.line(n); return; }
      const text = get(), at = partOffsets(text)[i] || 0;
      eds[0].line(text.slice(0, at).split("\n").length - 1 + n);
    },
    unmount() { drop(); host.remove(); },
  };
}
