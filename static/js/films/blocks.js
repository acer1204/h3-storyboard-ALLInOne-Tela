// Block list of a storyboard md. Live in the md view, read-only in history and in the film wizards.
//   mountBlocks(el, {ws:"md", onSelect})                       ticks, states and findings of the draft
//   mountBlocks(el, {plan, states, picks, cards, edits, onSelect})  read-only
//     plan = MdPlan, states = Map or object {block n: "done|run|queue|error|idle" or {state, detail}}
// Returns {unmount(), select(n), current(), update(options)}.
import { t } from "../core/i18n.js";
import { s2t } from "../core/s2t.js";
import { keyed } from "../core/dom.js";
import * as draft from "../core/draft.js";
import * as check from "../core/check.js";
import { E, put, badge, btn, clock, secs, thumb, scope, input, cardLabel, ensureCss } from "./util.js";
import { getPlan, onPlan, watchPlan, promptOf, isEdited } from "./plan.js";
import { followJob, blockStates } from "./states.js";
import { ranges, parseRanges, isUnwritten } from "./doc.js";
import "./actions.js";

const LEVEL = { block: "err", confirm: "warn", warn: "warn" };
const TONES = { done: "ok", run: "run", queue: "mut", error: "err", idle: "warn" };

export function mountBlocks(el, opt = {}) {
  ensureCss();
  const live = !!opt.ws && !opt.plan;
  const s = scope();
  let o = { ...opt }, current = opt.current || 0, lastTick = 0, job = null;

  const count = E("span", { class: "fm-count", role: "status" });
  const range = input("", () => {}, { class: "inp fm-range", placeholder: t("films.blocks.range_ph"), "aria-label": t("films.blocks.range") });
  range.addEventListener("change", typed);
  const tools = E("div", { class: "row fm-tools" },
    btn(t("films.blocks.all"), () => pick(null)), btn(t("films.blocks.invert"), invert), range);
  const head = E("div", { class: "fm-lhead", "data-field": "film.picks" }, count, live ? tools : null);
  const ol = E("ol", { class: "fm-blocks", "aria-label": t("films.blocks.title") });
  put(el, head, ol);
  el.classList.add("fm-list");

  if (live) {
    s.add(watchPlan());
    s.add(check.watch(o.ws));
    s.add(onPlan(() => { follow.key(getPlan().plan ? getPlan().plan.md_key : ""); draw(); }));
    s.add(draft.on(o.ws, () => draw()));
    s.add(check.on(o.ws, () => draw()));
  }
  const follow = live ? followJob("md", (row) => { job = row; draw(); }) : null;
  if (follow) { s.add(() => follow.end()); follow.key(getPlan().plan ? getPlan().plan.md_key : ""); }

  const plan = () => (live ? getPlan().plan : o.plan);
  const numbers = () => (plan() ? plan().doc.blocks.map((b) => b.n) : []);
  const picks = () => { const p = live ? draft.get(o.ws).film.picks : o.picks; return p === null || p === undefined ? numbers() : p; };

  function pick(list) {
    const all = numbers();
    const next = list === null || (all.length && all.every((n) => list.includes(n))) ? null : [...new Set(list)].filter((n) => all.includes(n)).sort((a, b) => a - b);
    draft.patch(o.ws, "film.picks", next, "films");
    draw();
  }
  function invert() { const now = picks(); pick(numbers().filter((n) => !now.includes(n))); }
  function typed() {
    if (!range.value.trim()) return pick(null);          // the empty box stands for all blocks
    const list = parseRanges(range.value, numbers().length), bad = !list || !list.length;
    range.classList.toggle("bad", bad);
    if (!bad) pick(list);
  }
  function toggle(n, on, wide) {
    let now = picks();
    const span = wide && lastTick ? numbers().filter((x) => x >= Math.min(n, lastTick) && x <= Math.max(n, lastTick)) : [n];
    now = on ? now.concat(span) : now.filter((x) => !span.includes(x));
    lastTick = n;
    pick(now);
  }
  function choose(n, tell = true) {
    current = n;
    mark();
    if (tell && o.onSelect) o.onSelect(n);
  }
  function mark() {
    for (const li of ol.children) {
      const on = Number(li.dataset.n) === current;
      li.classList.toggle("on", on);
      li._main.setAttribute("aria-current", on ? "true" : "false");
    }
  }

  function states() {
    if (live) return blockStates(job);
    const out = new Map(), src = o.states;
    for (const [k, v] of src instanceof Map ? src : Object.entries(src || {})) {
      const x = typeof v === "string" ? { state: v } : v;
      out.set(Number(k), { tone: TONES[x.state] || "mut", text: t(`films.state.${x.state}`), ...x });
    }
    return out;
  }

  function issues() {
    const p = plan(), pre = live ? check.get(o.ws) : null, seen = new Set(), out = [];
    for (const i of [...((p && p.issues) || []), ...((pre && pre.issues) || [])]) {
      const id = `${i.code}|${i.block}|${i.field}`;
      if (i.block === null || i.block === undefined || seen.has(id)) continue;
      if (i.code === "md_invalid" && isUnwritten(p.doc, i.block, (i.details || i).line)) continue;      // the row already says that the prompt is missing
      seen.add(id); out.push(i);
    }
    return out;
  }

  function draw() {
    const p = plan();
    if (!p) { ol.replaceChildren(); count.textContent = ""; return; }
    const d = live ? draft.get(o.ws) : null, chosen = new Set(picks()), st = states(), found = issues();
    const whole = d ? d.form.md.render === "whole" : !!o.whole;
    const cards = live ? d.cards : o.cards || {};
    const blocks = p.doc.blocks, info = new Map((p.blocks || []).map((b) => [b.n, b]));
    const lo = Math.min(...chosen), hi = Math.max(...chosen);
    const doneN = [...st.values()].filter((x) => x.state === "done").length;
    count.textContent = !live && !o.picks ? t("films.md.meta", { n: blocks.length, len: secs(p.seconds) }) : t("films.blocks.count", { n: blocks.length, picked: chosen.size, len: secs(blocks.filter((b) => chosen.has(b.n)).reduce((a, b) => a + b.end - b.start, 0)) })
      + (doneN ? " · " + t("films.blocks.done", { n: doneN }) : "");
    if (document.activeElement !== range) { range.value = chosen.size === blocks.length ? "" : ranges(chosen); range.classList.remove("bad"); }

    keyed(ol, blocks, (b) => b.n, (b) => row(b.n), (li, b) => {
      const on = chosen.has(b.n), extra = whole && !on && b.n > lo && b.n < hi;
      li.classList.toggle("off", !on && !extra);
      if (li._tick) { li._tick.checked = on; li._tick.setAttribute("aria-label", t("films.blocks.tick", { n: b.n })); }
      const x = info.get(b.n) || {};
      li._time.textContent = `${clock(b.start, 2)} – ${clock(b.end, 2)}`;
      li._len.textContent = secs(b.end - b.start) + (x.frames ? ` · ${t("films.frames", { n: x.frames })}` : "") + (x.windows > 1 && !whole ? ` · ${t("films.windows", { n: x.windows })}` : "");
      const state = st.get(b.n);
      const sig = JSON.stringify([state, x.tags, b.pictures, extra, whole && p.whole, found.filter((i) => i.block === b.n).map((i) => i.text), d && isEdited(d, b.n), o.edits && o.edits[b.n],
        Object.entries(cards).map(([k, c]) => [k, c.file && c.file.path, c.gone, c.desc])]);
      if (li._sig !== sig) {
        li._sig = sig;
        put(li._state, (d ? isEdited(d, b.n) : o.edits && o.edits[b.n]) ? badge(t("films.state.edited"), "mut", t("films.state.edited_why")) : null,
          state ? badge(state.text + (state.state === "run" && state.part ? ` ${Math.round(state.part * 100)}%` : ""), state.tone, state.detail) : null);
        put(li._refs, pictures(b, cards));
        const own = whole && p.whole ? ownerTags(p.whole, b.n, extra, on) : [];
        put(li._tags, own.map(([text, tone]) => badge(text, tone)), (x.tags || []).filter((g) => !/^(图片|圖片|不送图片|不送圖片|原片直出)/.test(g)).map((g) => E("span", { class: "chip", text: s2t(g) })));
        put(li._bad, state && state.state === "error" && state.detail ? E("li", { class: "e", text: state.detail }) : null,
          found.filter((i) => i.block === b.n).map((i) => E("li", { class: LEVEL[i.level] === "err" ? "e" : "w", text: i.text })));
      }
      const text = b.passthrough ? t("films.blocks.passthrough") : (d ? promptOf(d, b) : (o.edits && o.edits[b.n]) || b.prompt) || t("films.blocks.no_prompt");
      if (li._text.textContent !== text.slice(0, 260)) li._text.textContent = text.slice(0, 260);
    });
    mark();
  }

  function row(n) {
    const li = E("li", { class: "fm-block", data: { n } });
    if (live) {
      li._tick = E("input", { type: "checkbox" });
      li._tick.addEventListener("click", (ev) => toggle(n, li._tick.checked, ev.shiftKey));
    }
    li._time = E("span", { class: "fm-time" });
    li._len = E("span", { class: "fm-len" });
    li._state = E("span", { class: "fm-state" });
    li._refs = E("span", { class: "fm-refs" });
    li._tags = E("span", { class: "fm-tags" });
    li._text = E("span", { class: "fm-text" });
    li._bad = E("ul", { class: "fm-findings" });
    li._main = E("button", { type: "button", class: "fm-bmain", disabled: !live && !o.onSelect, on: { click: () => choose(n) } },
      E("span", { class: "fm-bhead" }, li._time, li._len, li._state), E("span", { class: "fm-bline" }, li._refs, li._tags), li._text);
    li.append(live ? E("label", { class: "fm-no" }, li._tick, E("b", { text: String(n).padStart(2, "0") })) : E("span", { class: "fm-no" }, E("b", { text: String(n).padStart(2, "0") })), E("div", { class: "fm-grow" }, li._main, li._bad));
    return li;
  }

  if (live) s.add(followFocus());
  draw();

  function followFocus() {
    const fn = (ev) => { const x = ev.detail || {}; if (x.ws === o.ws && x.block) choose(Number(x.block)); };
    window.addEventListener("h3:focus", fn);
    return () => window.removeEventListener("h3:focus", fn);
  }

  return {
    unmount() { s.end(); el.replaceChildren(); el.classList.remove("fm-list"); },
    select(n, scroll) { choose(n, false); if (scroll) { const li = [...ol.children].find((x) => Number(x.dataset.n) === n); if (li) li.scrollIntoView({ block: "nearest" }); } },
    current: () => current,
    update(next) { o = { ...o, ...next }; draw(); },
  };
}

/** Small pictures a block uses; a number without a card is marked. */
export function pictures(b, cards) {
  if (b.passthrough) return [];
  if (b.pictures === null) return [E("span", { class: "chip", text: t("films.blocks.all_pictures") })];
  if (!b.pictures.length) return [E("span", { class: "chip", text: t("films.blocks.no_pictures") })];
  return b.pictures.map((n) => {
    const c = cards[`image:${n}`], gone = !c || c.gone;
    return E("span", { class: "fm-ref" + (gone ? " miss" : ""), title: gone ? t("films.blocks.card_missing", { n }) : cardLabel(`image:${n}`, c) }, c && !c.gone ? thumb(c.file, { w: 160 }) : null, E("b", { text: String(n) }));
  });
}

function ownerTags(whole, n, extra, on) {
  const out = [];
  if (extra) out.push([t("films.blocks.included"), "warn"]);
  if (!on && !extra) return out;
  const at = (whole.owner || []).map((b, i) => (b === n ? i + 1 : 0)).filter(Boolean);
  if (at.length) out.push([t("films.blocks.owns", { list: ranges(at) }), "mut"]);
  else if ((whole.unused || []).includes(n)) out.push([t("films.blocks.unused"), "warn"]);
  return out;
}
