// Form fields bound to the draft of a workspace. Fields are created once and only updated afterwards,
// so typing, the caret and IME composition are never disturbed.
import { h } from "../core/dom.js";
import { t } from "../core/i18n.js";
import * as draft from "../core/draft.js";
import * as check from "../core/check.js";
import * as store from "../core/store.js";
import { read, range as rangeOf, isRef } from "./util.js";

export class Binder {
  constructor(ws) {
    this.ws = ws;
    this.fns = [];
    this.offs = [
      draft.on(ws, () => this.later()),
      check.on(ws, () => this.later()),
      ...["catalog", "about", "jobs", "status", "settings"].map((k) => store.on(k, () => this.later())),
    ];
    this.timer = 0;
    this.dead = false;
  }
  get d() { return draft.get(this.ws); }
  get form() { return this.d.form; }
  get mode() { return this.d.form.mode; }
  get ref() { return isRef(this.mode); }
  get pf() { return check.get(this.ws); }
  get eff() { return this.pf?.effective || null; }
  get(path) { return read(this.d, path); }
  set(path, value) { draft.patch(this.ws, path, value, "gen"); this.later(); }
  add(fn) { this.fns.push(fn); return this; }
  later() {
    if (this.timer || this.dead) return;
    this.timer = setTimeout(() => { this.timer = 0; this.sync(); }, 0);
  }
  sync() {
    if (this.dead || !this.d) return;
    for (const fn of this.fns) fn();
  }
  destroy() {
    this.dead = true;
    clearTimeout(this.timer);
    this.offs.forEach((off) => off?.());
    this.fns = [];
  }

  /** Why a field has no effect now, "" = it works. The list comes from the server. */
  lock(path) {
    const e = this.eff;
    if (!e || !(e.locked || []).includes(path)) return "";
    if (e.remake) return t("gen.lock.remake");
    if (this.pf.numbers?.windowed && ["form.cfg", "form.neg"].includes(path)) return t("gen.lock.windows");
    if (path === "form.window.on") return t("gen.lock.whole");
    if (path === "form.window.blend") return t("gen.lock.blend");
    if (path === "form.output.save") return t("gen.lock.save");
    if (path === "form.output.compare") return t("gen.lock.compare");
    if (path === "form.face.mode") return t("gen.face.inpaint");
    return t("gen.lock.other");
  }
}

function frame(b, o, control, { inline = false } = {}) {
  const hint = h("p", { class: "g-note", hidden: true });
  const box = h("div", { class: `fld g-fld${inline ? " g-inline" : ""}${o.cls ? " " + o.cls : ""}` });
  box.dataset.field = o.path;
  if (o.label && !inline && !o.bare) box.append(h("span", { class: "flabel" }, o.label));
  box.append(control, hint);
  b.add(() => {
    const show = o.show ? !!o.show() : true;
    box.hidden = !show;
    if (!show) return;
    const why = o.reason?.() || b.lock(o.path);
    const text = why || o.hint?.() || "";
    if (hint.textContent !== text) hint.textContent = text;
    hint.hidden = !text;
    hint.classList.toggle("why", !!why && !o.calm);
    o.apply(why);
  });
  return box;
}

const setText = (el, text) => { if (el.textContent !== text) el.textContent = text; };

export function select(b, o) {
  const inp = h("select", { class: "inp" });
  inp.setAttribute("aria-label", o.label);
  let sig = "";
  const get = o.get || (() => b.get(o.path));
  const set = o.set || ((v) => b.set(o.path, v));
  inp.addEventListener("change", () => {
    const list = o.options();
    const hit = list.find((x) => String(x[0]) === inp.value);
    if (hit) set(hit[0]);
  });
  return frame(b, {
    ...o,
    apply(why) {
      const list = o.options();
      const cur = get();
      if (!list.some((x) => String(x[0]) === String(cur ?? ""))) {
        list.push([cur ?? "", cur ? t("gen.notListed", { name: cur }) : t("gen.choose")]);
      }
      const s = JSON.stringify(list);
      if (s !== sig) {
        sig = s;
        inp.replaceChildren(...list.map(([v, label, off]) => {
          const opt = h("option", null, off ? `${label} (${off})` : String(label));
          opt.value = String(v);
          opt.disabled = !!off;
          return opt;
        }));
      }
      if (inp.value !== String(cur ?? "")) inp.value = String(cur ?? "");
      inp.disabled = !!why;
    },
  }, inp);
}

/** Number field. `blank:true` allows "" (= use the value of the preset). */
export function number(b, o) {
  const inp = h("input", { class: "inp", type: "number", inputmode: "decimal" });
  inp.setAttribute("aria-label", o.label);
  const get = o.get || (() => b.get(o.path));
  const set = o.set || ((v) => b.set(o.path, v));
  const lim = () => rangeOf(o.path, { min: o.min, max: o.max, step: o.step });
  const parse = () => {
    const raw = inp.value.trim();
    if (!raw) return inp.validity.badInput ? null : o.blank ? "" : null;
    const v = Number(raw);
    const r = lim();
    return Number.isFinite(v) && v >= r.min && v <= r.max ? (o.int ? Math.round(v) : v) : null;
  };
  inp.addEventListener("input", () => {
    const v = parse();
    inp.classList.toggle("bad", v === null);
    if (v !== null && !o.lazy) set(v);
  });
  inp.addEventListener("change", () => {
    let v = parse();
    if (v === null) {
      const raw = Number(inp.value);
      const r = lim();
      v = inp.value.trim() && Number.isFinite(raw) ? Math.min(r.max, Math.max(r.min, raw)) : get();
    }
    if (o.snap && v !== "") v = o.snap(v);
    set(v);
    inp.value = v ?? "";
    inp.classList.remove("bad");
  });
  return frame(b, {
    ...o,
    apply(why) {
      const r = lim();
      inp.min = r.min; inp.max = r.max; inp.step = o.free ? "any" : r.step ?? "any";
      const ph = o.placeholder?.() || "";
      if (inp.placeholder !== ph) inp.placeholder = ph;
      const cur = String(get() ?? "");
      if (document.activeElement !== inp && inp.value !== cur) inp.value = cur;
      inp.disabled = !!why;
    },
  }, inp);
}

export function text(b, o) {
  const inp = h("input", { class: "inp", type: "text", spellcheck: false, maxlength: o.max || 300 });
  inp.setAttribute("aria-label", o.label);
  const get = o.get || (() => b.get(o.path));
  const set = o.set || ((v) => b.set(o.path, v));
  inp.addEventListener("input", (e) => { if (!e.isComposing) set(inp.value); });
  inp.addEventListener("compositionend", () => set(inp.value));
  inp.addEventListener("change", () => { if (!inp.value.trim() && o.fallback) { set(o.fallback); inp.value = o.fallback; } });
  return frame(b, {
    ...o,
    apply(why) {
      const cur = String(get() ?? "");
      if (document.activeElement !== inp && inp.value !== cur) inp.value = cur;
      if (o.placeholder) inp.placeholder = o.placeholder();
      inp.disabled = !!why;
    },
  }, inp);
}

/** Row of buttons, one of them chosen. */
export function seg(b, o) {
  const box = h("div", { class: `seg g-seg${o.wrap ? " wrap" : ""}`, role: "radiogroup" });
  box.setAttribute("aria-label", o.label);
  const get = o.get || (() => b.get(o.path));
  const set = o.set || ((v) => b.set(o.path, v));
  let sig = "";
  let btns = [];
  box.addEventListener("keydown", (e) => {
    const dir = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
    if (!dir) return;
    e.preventDefault();
    const live = btns.filter((x) => !x.el.disabled);
    const i = live.findIndex((x) => x.el === document.activeElement);
    const to = live[(i + dir + live.length) % live.length];
    to?.el.focus();
    to?.el.click();
  });
  return frame(b, {
    ...o,
    apply(why) {
      const list = o.options();
      const s = JSON.stringify(list.map((x) => x.slice(0, 3)));
      if (s !== sig) {
        sig = s;
        btns = list.map(([v, label, off, glyph]) => {
          const el = h("button", { type: "button", role: "radio" }, glyph ? glyph() : null, h("span", null, label));
          if (off) el.title = off;
          el.addEventListener("click", () => set(v));
          return { el, v, off };
        });
        box.replaceChildren(...btns.map((x) => x.el));
      }
      const cur = get();
      const any = btns.some((x) => x.v === cur);
      btns.forEach((x, i) => {
        const on = x.v === cur;
        x.el.classList.toggle("on", on);
        x.el.setAttribute("aria-checked", on);
        x.el.tabIndex = on || (!any && i === 0) ? 0 : -1;
        x.el.disabled = !!why || !!x.off;
      });
    },
  }, box);
}

export function toggle(b, o) {
  const inp = h("input", { type: "checkbox" });
  const label = h("span", null, o.label);
  const box = h("label", { class: "switch" }, inp, label);
  const get = o.get || (() => b.get(o.path));
  const set = o.set || ((v) => b.set(o.path, v));
  inp.addEventListener("change", () => set(inp.checked));
  return frame(b, {
    ...o,
    apply(why) {
      inp.checked = o.forced?.() ?? !!get();
      inp.disabled = !!why;
      box.classList.toggle("off", !!why);
    },
  }, box, { inline: true });
}

/** Text line that follows the state; hidden while empty. */
export function line(b, fn, cls = "g-note") {
  const el = h("p", { class: cls, hidden: true });
  b.add(() => { const x = fn() || ""; setText(el, x); el.hidden = !x; });
  return el;
}

/** Show or hide an element with the state. */
export function when(b, el, fn) {
  b.add(() => { el.hidden = !fn(); });
  return el;
}

export const grid = (...kids) => h("div", { class: "g-two" }, ...kids);
