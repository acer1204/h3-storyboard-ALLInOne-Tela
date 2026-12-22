// LoRA helpers shared by the model bar and the models page: names, picker, row editor.
import { h, clear, keyed, debounce, fmtBytes } from "../core/dom.js";
import { icon } from "../core/icons.js";
import { t } from "../core/i18n.js";
import * as api from "../core/api.js";
import * as store from "../core/store.js";
import { sheet, toast, busy, emptyState } from "../core/ui.js";

export const STRENGTH = { min: -10, max: 10, step: 0.05 };
const SHOW = 300;

/** "MiniMax H3\\x.safetensors" -> {base: "x", folder: "MiniMax H3"}; display only. */
export function splitName(name) {
  const parts = String(name || "").split(/[\\/]/);
  const file = parts.pop() || "";
  return { base: file.replace(/\.(safetensors|gguf|sft|pt|pth|ckpt)$/i, ""), folder: parts.join(" / ") };
}

export const loraInfo = (name) => (store.get("loras") || []).find((l) => l.name === name) || null;

/** "" when tela can load this LoRA, else the reason. Unknown lists say nothing. */
export function loraProblem(name) {
  const list = store.get("loras");
  if (!list || !list.length || !name) return "";
  const info = loraInfo(name);
  if (!info) return t("shell.lora.gone");
  return info.ascii === false ? t("shell.model.ascii") : "";
}

export const clampStrength = (v) => Math.min(STRENGTH.max, Math.max(STRENGTH.min, Math.round(v * 1000) / 1000));

/** Reads the lists of ComfyUI again. */
export async function refreshLists(button) {
  try {
    const [cat, lor] = await busy(button, Promise.all([api.get("/api/catalog?fresh=1"), api.get("/api/loras?fresh=1")]));
    store.set("catalog", cat);
    store.set("loraDetails", !!lor.details);
    store.set("loras", lor.loras || []);
    toast(cat.offline ? t("shell.lists.offline") : t("shell.lists.done"), { kind: cat.offline ? "warn" : "ok" });
  } catch (err) { toast(err.message, { kind: "error" }); }
}

/** Filter + list. item(lora) -> {disabled, why, on, used}; pick(lora) on click. Returns {el, paint, off}. */
export function loraList({ item, pick, label }) {
  const search = h("input", { class: "inp", type: "search", placeholder: t("shell.lora.search"), "aria-label": t("shell.lora.search"), autocomplete: "off" });
  const count = h("p", { class: "hint", role: "status" });
  const box = h("div", { class: "sh-list", role: "group", "aria-label": label || t("shell.lora.list") });
  const paint = () => {
    const all = store.get("loras");
    const err = (store.get("loadErrors") || {}).loras;
    if (!all) {
      clear(box).append(err ? emptyState({ kind: "error", title: t("shell.lora.failed"), text: err.message })
        : emptyState({ kind: "loading", text: t("shell.loading") }));
      count.textContent = "";
      return;
    }
    const q = search.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
    const hits = all.filter((l) => q.every((w) => `${l.name} ${(l.words || []).join(" ")} ${l.base || ""}`.toLowerCase().includes(w)));
    count.textContent = q.length ? t("shell.lora.hits", { n: hits.length, all: all.length }) : t("shell.lora.count", { n: all.length });
    if (!hits.length) {
      clear(box).append(emptyState({ icon: "search", title: all.length ? t("shell.lora.none") : t("shell.lora.empty"), text: all.length ? "" : t("shell.lora.emptyText") }));
      return;
    }
    keyed(box, hits.slice(0, SHOW), (l) => l.name, (l) => {
      const { base, folder } = splitName(l.name);
      return h("button", { class: "sh-item", type: "button", title: l.name, onclick: () => pick(l) }, h("span", { class: "sh-name" }, base, h("small", null, folder)),
        h("span", { class: "sh-why badge b-warn", hidden: true }), h("span", { class: "hint num", style: { margin: 0 } }, l.size ? fmtBytes(l.size) : ""));
    }, (el, l) => {
      const s = item(l);
      const [, why] = el.children;
      el.disabled = !!s.disabled;
      el.classList.toggle("on", !!s.on);
      el.classList.toggle("used", !!s.used);
      el.setAttribute("aria-pressed", s.on ? "true" : "false");
      why.hidden = !s.why;
      why.textContent = s.why || "";
      const words = (l.words || []).join(", ");
      const small = el.querySelector("small");
      const text = [splitName(l.name).folder, words && t("shell.lora.words", { words: words.length > 90 ? `${words.slice(0, 90)}…` : words })].filter(Boolean).join(" · ");
      if (small.textContent !== text) small.textContent = text;
    });
    if (hits.length > SHOW) count.textContent += ` ${t("shell.lora.first", { n: SHOW })}`;
  };
  search.addEventListener("input", debounce(paint, 120));
  const offs = [store.on("loras", paint), store.on("loadErrors", paint)];
  paint();
  return { el: h("div", { class: "sh-rows" }, search, count, box), search, paint, off: () => offs.forEach((f) => f()) };
}

/** Dialog to choose LoRA files. used = names that are already there. Resolves to a list of names. */
export function pickLoras({ used = [], max = 50, one = false } = {}) {
  return new Promise((resolve) => {
    const chosen = new Set();
    let done = false;
    const list = loraList({
      item: (l) => ({
        on: chosen.has(l.name), used: used.includes(l.name),
        disabled: l.ascii === false || (used.includes(l.name) && !one),
        why: l.ascii === false ? t("shell.model.asciiShort") : used.includes(l.name) ? t("shell.lora.used") : "",
      }),
      pick: (l) => {
        if (one) { chosen.clear(); chosen.add(l.name); done = true; dlg.close("add"); return; }
        if (chosen.has(l.name)) chosen.delete(l.name);
        else if (used.length + chosen.size >= max) { toast(t("shell.lora.max", { n: max }), { kind: "warn" }); return; } else chosen.add(l.name);
        list.paint();
        label();
      },
    });
    const again = h("button", { class: "btn ghost mini", type: "button", onclick: () => refreshLists(again) }, icon("refresh", 14), t("shell.refresh"));
    const dlg = sheet({
      title: one ? t("shell.lora.swap") : t("shell.lora.add"), body: h("div", { class: "sh-rows" }, list.el, h("div", { class: "row" }, again)),
      buttons: one ? [] : [{ id: "cancel", label: t("shell.cancel"), kind: "ghost" }, { id: "add", label: t("shell.lora.addN", { n: 0 }), run: () => { done = true; } }],
      onClose: () => { list.off(); resolve(done ? [...chosen] : []); },
    });
    const add = dlg.el.querySelector("[data-id=add]");
    const label = () => { if (add) { add.disabled = !chosen.size; add.textContent = t("shell.lora.addN", { n: chosen.size }); } };
    label();
    list.search.focus();
  });
}

/**
 * Rows of LoRA with strength. get() -> rows [{lora, strength, on?}], set(rows).
 * toggles = with an on/off switch; field = data-field prefix ("loras"). Returns paint(issues).
 */
export function loraRows(box, { get, set, toggles = false, field = "" }) {
  box.classList.add("sh-loras");
  let dragged = -1;
  const at = (el) => [...box.children].indexOf(el);
  const change = (i, part) => set(get().map((r, n) => (n === i ? { ...r, ...part } : r)));
  const move = (from, to) => {
    const rows = [...get()];
    if (from < 0 || to < 0 || to >= rows.length || from === to) return;
    rows.splice(to, 0, rows.splice(from, 1)[0]);
    set(rows);
  };
  const create = () => {
    const on = toggles && h("label", { class: "switch", title: t("shell.lora.on") }, h("input", { type: "checkbox", "aria-label": t("shell.lora.on"), onchange: (e) => change(at(row), { on: e.target.checked }) }));
    const name = h("button", { class: "sh-name", type: "button", onclick: async () => {
      const i = at(row);
      const [lora] = await pickLoras({ one: true, used: get().map((r) => r.lora).filter((_, n) => n !== i) });
      if (lora) change(i, { lora });
    } });
    const strength = h("input", { class: "inp num", type: "number", inputmode: "decimal", ...STRENGTH, "aria-label": t("shell.lora.strength"), title: t("shell.lora.strength") });
    strength.addEventListener("input", () => {
      const v = strength.valueAsNumber;
      if (Number.isFinite(v)) change(at(row), { strength: clampStrength(v) });
    });
    strength.addEventListener("change", () => { strength.value = String(get()[at(row)]?.strength ?? 1); });
    const btn = (ic, label, run, danger) => h("button", { class: `iconbtn${danger ? " danger" : ""}`, type: "button", title: label, "aria-label": label, onclick: run }, icon(ic, 15));
    const grip = h("span", { class: "sh-grip", title: t("shell.lora.drag"), draggable: true }, icon("grip", 16));
    const row = h("div", { class: "sh-lora" }, grip, on || h("span"), name, h("span", { class: "sh-str" }, strength), h("span", { class: "sh-acts" },
      btn("up", t("shell.up"), () => { const i = at(row); move(i, i - 1); }), btn("down", t("shell.down"), () => { const i = at(row); move(i, i + 1); }),
      btn("close", t("shell.remove"), () => { const i = at(row); set(get().filter((_, n) => n !== i)); }, true)));
    grip.addEventListener("dragstart", (e) => { dragged = at(row); e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/x-h3tela-row", String(dragged)); e.dataTransfer.setDragImage(row, 10, 10); });
    grip.addEventListener("dragend", () => { dragged = -1; });
    row.addEventListener("dragover", (e) => { if (dragged >= 0) { e.preventDefault(); row.classList.add("dragover"); } });
    row.addEventListener("dragleave", () => row.classList.remove("dragover"));
    row.addEventListener("drop", (e) => { row.classList.remove("dragover"); if (dragged < 0) return; e.preventDefault(); move(dragged, at(row)); dragged = -1; });
    return row;
  };
  return (issues = []) => {
    const rows = get();
    keyed(box, rows, (r) => r.lora, create, (el, r, i) => {
      const [grip, on, name, str, acts] = el.children;
      const { base, folder } = splitName(r.lora);
      const problem = issues.find((x) => x.field === `${field}.${i}` && x.level !== "warn")?.text || loraProblem(r.lora);
      if (field) el.dataset.field = `${field}.${i}`;
      el.classList.toggle("off", toggles && !r.on);
      el.classList.toggle("bad", !!problem && (!toggles || r.on));
      el.classList.toggle("one", rows.length < 2);
      if (toggles) on.firstChild.checked = !!r.on;
      const sign = `${base}|${folder}|${problem}`;
      if (name.dataset.sign !== sign) {
        name.dataset.sign = sign;
        name.title = r.lora;
        clear(name).append(base || t("shell.lora.choose"), h("small", problem ? { style: { color: "var(--err)" } } : null, problem || folder));
      }
      const input = str.firstChild;
      if (document.activeElement !== input) input.value = String(r.strength);
      acts.children[0].disabled = i === 0;
      acts.children[1].disabled = i === rows.length - 1;
    });
  };
}
