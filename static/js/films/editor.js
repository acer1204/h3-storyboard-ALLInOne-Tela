// Editor of one storyboard block, of the md header and of the raw text.
import { t } from "../core/i18n.js";
import * as draft from "../core/draft.js";
import { toast, ask, menu } from "../core/ui.js";
import { mountEditor } from "../prompt/editor.js";
import { withOwnSound } from "../prompt/bits.js";
import { E, put, btn, badge, fld, select, seg, tick, toggle, input, clock, parseClock, scope, clone, hint, thumb, cardList, cardLabel, errText, findingList, keepFocus } from "./util.js";
import { getPlan, currentPlan, onPlan, onSettle, commit, setEdit, promptOf, isEdited, foldEdits, WS } from "./plan.js";
import * as doc from "./doc.js";

const WAIT = 700;
const RANGE_ERR = { time: "films.ed.err.time", short: "films.ed.err.short", before: "films.ed.err.before", after: "films.ed.err.after" };

/** {show(n), reset(), unmount()}; onSelect(n) asks the list to follow. */
export function mountBlockEditor(el, { onSelect, onBack }) {
  const s = scope();
  let n = 0, work = null, editor = null, timer = 0, dirty = false, shown = "", push = null, promptTimer = 0, pendingPrompt = null;
  el.classList.add("fm-editor");

  s.add(onPlan(sync));
  s.add(draft.on(WS, (d, origin) => { if (origin !== "films") sync(); }));
  s.listen(window, "h3:prompt-insert", (ev) => {
    const x = ev.detail || {};
    if (x.ws === WS && editor) { editor.insert(x.text); }
  });

  const d = () => draft.get(WS);
  const block = () => work && work.blocks.find((b) => b.n === n);
  /** Does the model hear video 1 in this block, so that <Audio 1> means its sound? */
  const ownSound = () => { const b = block(); return !!b && (b.sound === "source" || (!b.sound && d().form.audio === "forced")); };
  const index = () => work.blocks.findIndex((b) => b.n === n);

  function sync() {
    const p = currentPlan();
    if (!p) { work = null; shown = ""; dirty = false; clearTimeout(timer); drop(); return; }
    if (dirty) return;                               // our own newer change is on its way
    work = clone(p.doc);
    if (!block()) n = work.blocks.length ? work.blocks[0].n : 0;
    draw();
  }

  function drop() { if (editor) { editor.unmount(); editor = null; } put(el); }

  /** Change fields of the block at once, write the md a moment later. */
  function change(fields) {
    const i = index();
    if (i < 0) return;
    work.blocks = work.blocks.map((b, k) => (k === i ? { ...b, ...fields } : b));
    later();
  }
  function later() { dirty = true; clearTimeout(timer); timer = setTimeout(save, WAIT); }
  async function save() {
    clearTimeout(timer);
    if (!dirty || !work) return;
    dirty = false;
    try { await commit(work.header, work.blocks); }
    catch (e) { toast(errText(e), { kind: "error" }); return false; }
  }
  /** Structure change: write now and show block `then`. */
  async function structure(list, then) {
    if (!list) return;
    clearTimeout(timer); dirty = false; flushPrompt();
    work = { ...work, blocks: list };
    try {
      const next = await commit(work.header, list);
      n = Math.max(1, Math.min(then, next.blocks.length));
      work = clone(next); shown = "";
      draw();
      onSelect(n);
    } catch (e) { toast(errText(e), { kind: "error" }); sync(); }
  }

  function flushPrompt() {
    clearTimeout(promptTimer);
    if (pendingPrompt === null) return;
    const { at, text } = pendingPrompt;
    pendingPrompt = null;
    const b = work && work.blocks.find((x) => x.n === at);
    if (!b || !text.trim()) return;
    if (!b.prompt.trim()) { work.blocks = work.blocks.map((x) => (x.n === at ? { ...x, prompt: text } : x)); later(); }   // an empty block cannot stay empty in the md
    else setEdit(at, text);
    marks();
  }

  let ui = {};
  function draw() {
    const b = block();
    if (!b) { drop(); shown = ""; put(el, hint(t("films.ed.none"))); return; }
    const key = `${n}`;
    if (shown !== key || !editor) build(b); else fill(b);
    shown = key;
    marks();
  }

  function build(b) {
    flushPrompt();
    if (editor) { editor.unmount(); editor = null; }
    const u = (ui = {});
    u.title = E("b", { class: "fm-edno" });
    u.edited = E("span");
    u.prev = btn("", () => step(-1), { ic: "up", title: t("films.ed.prev"), cls: "fm-icon" });
    u.next = btn("", () => step(1), { ic: "down", title: t("films.ed.next"), cls: "fm-icon" });
    u.more = btn("", (ev) => more(ev.currentTarget), { ic: "dots", title: t("films.ed.more"), cls: "fm-icon" });
    const head = E("div", { class: "fm-edhead" }, btn(t("films.ed.back"), () => onBack && onBack(), { ic: "back", cls: "fm-backbtn" }), u.title, u.edited, E("span", { class: "fsep" }), u.prev, u.next, u.more);

    // prompt
    u.promptBox = E("div", { class: "fm-prompt", "data-field": "form.md.edits" });
    u.restore = btn(t("films.ed.restore"), () => { pendingPrompt = null; clearTimeout(promptTimer); setEdit(n, null); editor.set(block().prompt); marks(); }, { ic: "reset", title: t("films.ed.restore_why") });
    const prompt = E("div", { class: "fld" }, E("div", { class: "row fm-lab" }, E("span", { class: "flabel", text: t("films.ed.prompt") }), E("span", { class: "fsep" }), u.restore), u.promptBox, u.count = E("p", { class: "hint" }));
    editor = mountEditor(u.promptBox, { value: promptOf(d(), b), rows: 8, onInput: typed, cards: () => withOwnSound(new Map(Object.entries(d().cards || {})), ownSound() ? "forced" : "") });
    u.promptBox.addEventListener("focusout", () => {
      if (!editor || u.promptBox.contains(document.activeElement)) return;
      if (!editor.get().trim() && block() && block().prompt.trim()) { editor.set(block().prompt); setEdit(n, null); pendingPrompt = null; marks(); toast(t("films.ed.empty_is_restore"), { kind: "info" }); }
      else flushPrompt();
    });

    // time
    u.start = input(clock(b.start), () => {}, { class: "inp fm-clock", inputmode: "decimal" });
    u.end = input(clock(b.end), () => {}, { class: "inp fm-clock", inputmode: "decimal" });
    u.len = input("", () => {}, { class: "inp fm-clock", inputmode: "decimal" });
    for (const [box, kind] of [[u.start, "start"], [u.end, "end"], [u.len, "len"]]) {
      box.addEventListener("change", () => time(kind));
      box.addEventListener("keydown", (ev) => { if (ev.key === "Enter") { ev.preventDefault(); time(kind); } });
    }
    u.err = E("p", { class: "fm-bad", role: "alert" });
    if (push === null) push = d().form.mode !== "replace";
    u.push = tick(t("films.ed.push"), push, (on) => { push = on; });
    const times = E("div", null, E("div", { class: "fm-g3" }, fld(t("films.ed.start"), u.start), fld(t("films.ed.end"), u.end), fld(t("films.ed.len"), u.len)), u.err, u.push);

    // pictures
    u.pics = E("div", { class: "fm-pics" });
    u.picMode = seg([["all", t("films.ed.pic_all")], ["some", t("films.ed.pic_some")], ["none", t("films.ed.pic_none")]], "all", (v) => {
      const have = cardList(d().cards).map((x) => x[1]);
      change({ pictures: v === "all" ? null : v === "none" ? [] : have.length ? have : [1] });
      fill(block());
    }, { label: t("films.ed.pictures") });
    const pics = fld(t("films.ed.pictures"), E("div", null, u.picMode.el, u.pics));

    // join, sound
    u.join = seg([["cut", t("films.ed.join_cut")], ["continue", t("films.ed.join_cont")], ["fade", t("films.ed.join_fade")]], "cut", (v) => {
      change({ continue: v === "continue", relay: false, transition: v === "fade" ? 12 : 0 });
      fill(block());
    }, { label: t("films.ed.join") });
    u.fade = input("", (v) => change({ transition: Math.max(2, Math.min(48, Math.round(Number(v)) || 12)) }), { type: "number", min: 2, max: 48, class: "inp fm-num", "aria-label": t("films.ed.fade_frames") });
    u.fadeBox = E("span", { class: "fm-inline" }, u.fade, t("films.ed.fade_unit"));
    u.joinHint = E("p", { class: "hint" });
    const join = fld(t("films.ed.join"), E("div", null, E("div", { class: "row" }, u.join.el, u.fadeBox), u.joinHint));
    u.sound = select([["", t("films.ed.sound_form")], ["source", t("films.ed.sound_source")], ["generated", t("films.ed.sound_gen")]], b.sound, (v) => change({ sound: v }));

    // special
    u.pass = toggle(t("films.ed.pass"), b.passthrough, (on) => { change({ passthrough: on, ...(on ? { continue: false, relay: false, transition: 0 } : {}) }); fill(block()); });
    u.passHint = E("p", { class: "hint", text: t("films.ed.pass_hint") });
    u.video = toggle(t("films.ed.video"), b.video, (on) => change({ video: on }));
    u.first = select([], "", (v) => change({ first: Number(v) }));
    u.aspect = select([["", t("films.ed.by_header")], ...doc.RATIOS.map((r) => [r, r])], b.aspect, (v) => change({ aspect: v }));
    u.seg = segmentPicker((v) => change({ segment: v }), t("films.ed.by_header"));
    u.face = facePicker((v) => change(v), t("films.ed.by_header"));
    u.mode = modePicker((v) => change({ mode: v }), t("films.ed.by_header"));
    u.other = E("div");
    u.gen = E("div", { class: "fm-stack" }, pics, join, E("div", { class: "fm-g2" }, fld(t("films.ed.sound"), u.sound), fld(t("films.ed.first"), u.first)),
      E("details", { class: "fm-more" }, E("summary", { text: t("films.ed.special") }), E("div", { class: "fm-stack" }, u.video, E("div", { class: "fm-g2" }, fld(t("films.ed.aspect"), u.aspect), u.seg.el, u.face.el, fld(t("films.ed.mode"), u.mode)), u.other)));
    put(el, head, E("div", { class: "fm-edbody" }, u.promptWrap = prompt, times, u.pass, u.passHint, u.gen));
    fill(b);
  }

  function fill(b) {
    const u = ui, i = index(), cards = d().cards || {};
    if (!u.title) return;
    u.title.textContent = t("films.block_n", { n: b.n });
    u.prev.disabled = i <= 0; u.next.disabled = i >= work.blocks.length - 1;
    u.start.set(clock(b.start)); u.end.set(clock(b.end)); u.len.set(String(doc.length(b)));
    u.push.hidden = i >= work.blocks.length - 1;
    if (!pendingPrompt && !u.promptBox.contains(document.activeElement)) { const text = promptOf(d(), b); if (editor.get() !== text) editor.set(text); }
    u.promptWrap.hidden = b.passthrough;
    const film = !!cards["video:1"];                 // both switches are about the source film
    u.pass.hidden = !film && !b.passthrough; u.video.hidden = !film;
    u.gen.hidden = b.passthrough; u.pass.box.checked = b.passthrough; u.passHint.hidden = !b.passthrough;
    u.picMode.set(b.pictures === null ? "all" : b.pictures.length ? "some" : "none");
    const nums = [...new Set([...cardList(cards).map((x) => x[1]), ...(b.pictures || [])])].sort((x, y) => x - y);
    u.pics.hidden = !(b.pictures && b.pictures.length);
    const sig = JSON.stringify([nums, b.pictures, nums.map((x) => cards[`image:${x}`] && [cards[`image:${x}`].file.path, cards[`image:${x}`].desc])]);
    if (u.pics._sig !== sig) {
      u.pics._sig = sig;
      keepFocus(u.pics, () => put(u.pics, nums.map((x) => pictureToggle(x, cards, (b.pictures || []).includes(x), (on) => {
        const now = new Set(block().pictures || []);
        if (on) now.add(x); else now.delete(x);
        change({ pictures: [...now].sort((p, q) => p - q) });
        fill(block());
      }))));
    }
    u.join.set(b.transition ? "fade" : b.continue || b.relay ? "continue" : "cut");
    u.fadeBox.hidden = !b.transition; u.fade.set(b.transition || 12);
    const why = i === 0 ? t("films.ed.join_first") : (b.continue || b.relay) && d().form.mode !== "multi" ? t("films.ed.join_multi") : (b.continue || b.relay || b.transition) && d().form.md.render === "whole" ? t("films.ed.join_whole") : t(b.transition ? "films.ed.how_fade" : b.continue || b.relay ? "films.ed.how_cont" : "films.ed.how_cut");
    u.joinHint.textContent = why; u.joinHint.hidden = !why;
    u.join.el.querySelectorAll("button").forEach((x, k) => { x.disabled = i === 0 && k > 0; });
    put(u.first, E("option", { value: "0" }, t("films.ed.first_none")), [...new Set([...cardList(cards).map((x) => x[1]), ...(b.first ? [b.first] : [])])].map((x) => E("option", { value: String(x) }, cardLabel(`image:${x}`, cards[`image:${x}`]))));
    u.first.value = String(b.first || 0);
    if (document.activeElement !== u.sound) u.sound.value = b.sound;
    if (document.activeElement !== u.aspect) { if (b.aspect && !doc.RATIOS.includes(b.aspect) && ![...u.aspect.options].some((o) => o.value === b.aspect)) u.aspect.append(E("option", { value: b.aspect }, t("films.ed.aspect_bad", { r: b.aspect }))); u.aspect.value = b.aspect; }
    u.video.box.checked = b.video;
    u.seg.set(b.segment); u.face.set(b); u.mode.value = b.mode || "";
    put(u.other, b.split && b.split.length ? hint(t("films.ed.split_note", { list: b.split.map((x) => clock(x, 2)).join("、") })) : null, b.other && b.other.length ? E("div", null, hint(t("films.ed.other")), E("pre", { class: "fm-pre", text: b.other.join("\n") })) : null);
  }

  function marks() {
    const b = block();
    if (!b || !ui.edited) return;
    const edited = isEdited(d(), b.n);
    put(ui.edited, edited ? badge(t("films.state.edited"), "mut") : null);
    ui.restore.hidden = !edited;
    ui.count.textContent = editor ? t("films.ed.chars", { n: editor.get().length }) : "";
  }

  function typed(text) {
    pendingPrompt = { at: n, text: text === undefined ? editor.get() : text };
    clearTimeout(promptTimer);
    promptTimer = setTimeout(flushPrompt, 350);
    if (ui.count) ui.count.textContent = t("films.ed.chars", { n: editor.get().length });
  }

  function time(kind) {
    const b = block();
    if (!b) return;
    let start = parseClock(ui.start.value), end = parseClock(ui.end.value);
    if (kind === "len") { const len = parseClock(ui.len.value); start = b.start; end = len === null ? null : Math.round((b.start + len) * 1000) / 1000; }
    if (kind !== "len" && start === b.start && end === b.end || kind === "len" && end === b.end) { ui.err.textContent = ""; return; }
    const r = doc.setRange(work.blocks, index(), start, end, push);
    ui.err.textContent = r.error ? t(RANGE_ERR[r.error]) : "";
    ui[kind === "start" ? "start" : kind === "end" ? "end" : "len"].classList.toggle("bad", !!r.error);
    if (r.error) return;
    work.blocks = r.blocks;
    later();
    fill(block());
    ui.start.value = clock(block().start); ui.end.value = clock(block().end); ui.len.value = String(doc.length(block()));
  }

  function step(dir) {
    const b = work.blocks[index() + dir];
    if (b) { show(b.n); onSelect(b.n); }
  }

  function more(anchor) {
    flushPrompt();
    const i = index(), last = i >= work.blocks.length - 1, b = work.blocks[i];
    menu(anchor, [
      { id: "add", label: t("films.ed.add_after"), run: () => structure(doc.insertAfter(work.blocks, i), n + 1) },
      { id: "dup", label: t("films.ed.dup"), run: () => structure(doc.duplicate(work.blocks, i), n + 1) },
      { id: "split", label: t("films.ed.split"), run: split },
      { id: "merge", label: t("films.ed.merge"), disabled: last, why: t("films.ed.is_last"), run: () => structure(doc.mergeNext(work.blocks, i, (x) => promptOf(d(), x)), n) },
      { id: "up", label: t("films.ed.move_up"), disabled: i === 0, why: t("films.ed.is_first"), run: () => structure(doc.move(work.blocks, i, -1), n - 1) },
      { id: "down", label: t("films.ed.move_down"), disabled: last, why: t("films.ed.is_last"), run: () => structure(doc.move(work.blocks, i, 1), n + 1) },
      { id: "del", label: t("films.ed.del"), disabled: work.blocks.length < 2, why: t("films.ed.only_one"), run: () => del(b, last) },
    ]);
  }
  async function split() {
    const b = block(), mid = Math.round((b.start + b.end) / 2 * 10) / 10;
    const a = await ask({ title: t("films.ed.split_q"), body: t("films.ed.split_body", { a: clock(b.start, 2), b: clock(b.end, 2) }), input: { value: clock(mid, 2), placeholder: "00:04.10" },
      buttons: [{ id: "no", label: t("films.cancel"), kind: "ghost" }, { id: "ok", label: t("films.ed.split"), kind: "primary" }] });
    if (!a || a.id !== "ok") return;
    const list = doc.splitAt(work.blocks, index(), parseClock(a.value));
    if (!list) return toast(t("films.ed.split_bad"), { kind: "error" });
    structure(list, n);
  }
  async function del(b, last) {
    const a = await ask({ title: t("films.ed.del_q", { n: b.n }), body: last ? t("films.ed.del_last") : t("films.ed.del_body"),
      buttons: [{ id: "no", label: t("films.cancel"), kind: "ghost" }, ...(last ? [] : [{ id: "gap", label: t("films.ed.del_gap"), kind: "ghost" }]), { id: "yes", label: last ? t("films.ed.del") : t("films.ed.del_close"), kind: "danger" }] });
    if (!a || a.id === "no") return;
    structure(doc.remove(work.blocks, index(), a.id === "yes"), b.n);
  }

  function show(no) {
    if (no === n && shown) return;
    flushPrompt();
    if (dirty) save();
    n = no;
    if (work) draw(); else sync();
  }

  s.listen(window, "pagehide", () => { flushPrompt(); save(); });
  s.add(onSettle(() => { flushPrompt(); return save(); }));
  sync();
  return { show, current: () => n, unmount() { flushPrompt(); save(); s.end(); if (editor) editor.unmount(); editor = null; el.replaceChildren(); } };
}

/** Picture button that can be switched on and off. */
export function pictureToggle(num, cards, on, onChange) {
  const c = cards[`image:${num}`], miss = !c || c.gone;
  const b = E("button", { type: "button", "data-row": `pic${num}`, class: "fm-pick" + (on ? " on" : "") + (miss ? " miss" : ""), "aria-pressed": String(on), title: miss ? t("films.blocks.card_missing", { n: num }) : cardLabel(`image:${num}`, c),
    on: { click: () => onChange(!on) } }, thumb(c && c.file, { w: 160 }), E("span", { text: miss ? t("films.card.image", { n: num }) : cardLabel(`image:${num}`, c) }));
  return b;
}

function segmentPicker(onChange, inherit) {
  const kind = select([["", inherit], ["whole", t("films.seg.whole")], ["context", t("films.seg.context")], ["chain", t("films.seg.chain")]], "", (v) => {
    onChange(!v ? null : v === "whole" ? { kind: v, window: 0, overlap: 0 } : v === "chain" ? { kind: v, window: 124, overlap: 22 } : { kind: v, window: 141, overlap: 39 });
    set(!v ? null : { kind: v, window: v === "chain" ? 124 : 141, overlap: v === "chain" ? 22 : 39 });
  });
  const win = E("select", { class: "inp", "aria-label": t("films.seg.window"), on: { change: send } });
  const over = E("select", { class: "inp", "aria-label": t("films.seg.overlap"), on: { change: send } });
  const size = E("div", { class: "fm-g2 fm-tight" }, win, over);
  function send() { onChange({ kind: kind.value, window: Number(win.value), overlap: Number(over.value) }); }
  function options(box, list, value, key) {
    const all = list.includes(value) || !value ? list : [...list, value].sort((a, b) => a - b);
    put(box, all.map((x) => E("option", { value: String(x) }, t(key, { n: x, s: (x / 24).toFixed(1) }))));
    box.value = String(value);
  }
  function set(seg_) {
    if ([kind, win, over].includes(document.activeElement) && kind.value === ((seg_ && seg_.kind) || "")) return;
    kind.value = (seg_ && seg_.kind) || "";
    size.hidden = !seg_ || seg_.kind === "whole";
    if (size.hidden) return;
    const chain = seg_.kind === "chain";
    options(win, chain ? doc.CHAIN_WINDOWS : doc.CONTEXT_WINDOWS, seg_.window, "films.seg.w_n");
    options(over, chain ? doc.CHAIN_OVERLAPS : doc.CONTEXT_OVERLAPS, seg_.overlap, "films.seg.o_n");
  }
  size.hidden = true;
  return { el: fld(t("films.seg.title"), E("div", { class: "fm-stack" }, kind, size)), set };
}

function facePicker(onChange, inherit) {
  let now = { face: null, depth: null, mask: null };
  const box = select([["", inherit], ["off", t("films.face.off")], ["white", t("films.face.white")]], "", (v) => { now = { ...now, face: v || null, ...(v === "white" ? {} : { depth: null, mask: null }) }; onChange(now); set(now); });
  const depth = select([["", t("films.face.depth_form")], ...[1, 2, 3, 4, 5, 6].map((x) => [String(x), t("films.face.depth_n", { n: x })])], "", (v) => { now = { ...now, depth: v ? Number(v) : null }; onChange(now); }, { "aria-label": t("films.face.depth") });
  const size = input("", () => {}, { type: "number", min: 60, max: 300, placeholder: "130", "aria-label": t("films.face.size") });
  const up = input("", () => {}, { type: "number", min: -50, max: 50, placeholder: "-10", "aria-label": t("films.face.up") });
  for (const x of [size, up]) x.addEventListener("change", () => {
    const a = Number(size.value), b = Number(up.value);
    now = { ...now, mask: size.value === "" && up.value === "" ? null : [Math.max(60, Math.min(300, size.value === "" ? 130 : a)), Math.max(-50, Math.min(50, up.value === "" ? -10 : b))] };
    onChange(now);
  });
  const more = E("div", { class: "fm-stack fm-tight" }, depth, E("div", { class: "fm-g2 fm-tight" }, size, up), hint(t("films.face.mask_hint")));
  function set(b) {
    now = { face: b.face || null, depth: b.depth || null, mask: b.mask || null };
    if (document.activeElement !== box) box.value = now.face || "";
    more.hidden = now.face !== "white";
    if (document.activeElement !== depth) depth.value = now.depth ? String(now.depth) : "";
    size.set(now.mask ? now.mask[0] : ""); up.set(now.mask ? now.mask[1] : "");
  }
  return { el: fld(t("films.face.title"), E("div", { class: "fm-stack" }, box, more)), set };
}

const modePicker = (onChange, inherit) => select([["", inherit], ["swap", t("films.ed.mode_swap")], ["off", t("films.ed.mode_off")]], "", onChange);

/** Header fields of the md. */
export function mountHeaderEditor(el) {
  const s = scope();
  let work = null, timer = 0, dirty = false;
  const title = input("", (v) => change("title", v), { placeholder: t("films.md.unnamed") });
  const aspect = select([["", t("films.head.aspect_form")], ...doc.RATIOS.map((r) => [r, r])], "", (v) => change("aspect", v));
  const sg = segmentPicker((v) => change("segment", v), t("films.head.not_set"));
  const face = facePicker((v) => { if (!work) return; Object.assign(work.header, { face: v.face, depth: v.depth, mask: v.mask }); later(); }, t("films.head.not_set"));
  const mode = modePicker((v) => change("mode", v), t("films.head.not_set"));
  const hold = input("", (v, box) => { const x = parseClock(v || "0"); box.classList.toggle("bad", x === null || x > 600); if (x !== null && x <= 600) change("hold", x); }, { inputmode: "decimal" });
  const audio = toggle(t("films.head.audio_block"), false, (on) => change("audio_block", on));
  const other = E("div");
  const fold = btn(t("films.head.fold"), async () => { try { await foldEdits(); toast(t("films.head.folded"), { kind: "ok" }); } catch (e) { toast(errText(e), { kind: "error" }); } }, { ic: "check", title: t("films.head.fold_why") });
  put(el, E("div", { class: "fm-g2" }, fld(t("films.head.title"), title), fld(t("films.head.aspect"), aspect), sg.el, face.el, fld(t("films.ed.mode"), mode), fld(t("films.head.hold"), hold, { hint: t("films.head.hold_hint") })), audio, hint(t("films.head.audio_hint")), other, E("div", { class: "row" }, fold));

  function change(key, v) { if (!work) return; if (key === "title") work.title = v; else work.header[key] = v; later(); }
  function later() { dirty = true; clearTimeout(timer); timer = setTimeout(save, WAIT); }
  async function save() {
    clearTimeout(timer);
    if (!dirty || !work || !currentPlan()) return;
    dirty = false;
    try { await commit(work.header, currentPlan().doc.blocks, { title: work.title }); } catch (e) { toast(errText(e), { kind: "error" }); return false; }
  }
  function draw() {
    const p = currentPlan();
    if (!p) { work = null; dirty = false; clearTimeout(timer); return; }
    if (dirty) return;
    work = clone(p.doc);
    const h = work.header;
    title.set(work.title);
    if (h.aspect && ![...aspect.options].some((o) => o.value === h.aspect)) aspect.append(E("option", { value: h.aspect }, t("films.ed.aspect_bad", { r: h.aspect })));
    if (document.activeElement !== aspect) aspect.value = h.aspect || "";
    sg.set(h.segment); face.set(h); mode.value = h.mode || "";
    hold.set(h.hold ? String(h.hold) : ""); audio.box.checked = !!h.audio_block;
    put(other, h.other && h.other.length ? [hint(t("films.head.other")), E("pre", { class: "fm-pre", text: h.other.join("\n") })] : null);
    fold.disabled = !Object.keys(draft.get(WS).form.md.edits || {}).length;
  }
  s.add(onPlan(draw)); s.add(draft.on(WS, draw)); s.add(onSettle(save));
  draw();
  return { unmount() { save(); s.end(); el.replaceChildren(); } };
}

/** The md as text, with the errors of the parser; a click on an error goes to its line. */
export function mountRaw(el) {
  const s = scope();
  const as = (n) => n, key = (text, edits) => JSON.stringify([text, edits || {}]);
  let timer = 0, made = "", filled = "", at = as;      // made: text and edits that the box stands for; at: line of the md to line in the box
  const errs = E("div");
  const box = E("textarea", { class: "area fm-raw", spellcheck: false, "aria-label": t("films.raw.title"), readOnly: true,
    on: { input: () => { clearTimeout(timer); timer = setTimeout(save, WAIT); } } });
  put(el, hint(t("films.raw.hint")), errs, E("div", { "data-field": "form.md.text" }, box));
  /** Shows the md with the changed prompts in it. Nothing is stored before the user changes the box. */
  function fill() {
    const { text, edits } = draft.get(WS).form.md, now = key(text, edits), st = getPlan();
    if (now === made || !box.readOnly && (box.value !== filled || document.activeElement === box)) return;
    const own = Object.keys(edits || {}).length > 0, wait = own && (st.loading || !!st.error || !currentPlan());
    const x = own && !wait ? doc.withPrompts(text, st.plan.doc.blocks, edits) : { text, line: as };
    box.readOnly = wait; box.value = x.text; filled = box.value; at = x.line; made = wait ? "" : now;
  }
  function save() {
    clearTimeout(timer);
    if (box.readOnly || box.value === filled) return;
    const count = (x) => (x.match(new RegExp(doc.MARK.source, "gim")) || []).length, moved = count(draft.get(WS).form.md.text) !== count(box.value);
    filled = box.value; made = key(filled, {}); at = as;
    draft.edit(WS, (set) => { set("form.md.edits", {}); if (moved) set("film.picks", null); set("form.md.text", filled); }, "films-raw");
  }
  function draw() {
    const p = getPlan().plan;
    fill();
    put(errs, p ? findingList([...p.doc.errors.filter((x) => !doc.isUnwritten(p.doc, x.block, x.line)).map((x) => ({ ...x, level: "error" })), ...p.doc.warnings.map((x) => ({ ...x, level: "warn" }))].map((x) => ({ ...x, line: x.line && at(x.line) })), (f) => line(f.line)) : null);
  }
  function line(no) {
    if (!no) return;
    const lines = box.value.split("\n"), from = lines.slice(0, no - 1).reduce((a, x) => a + x.length + 1, 0);
    box.focus(); box.setSelectionRange(from, from + (lines[no - 1] || "").length);
    const y = (box.scrollHeight / Math.max(1, lines.length)) * (no - 1);
    box.scrollTop = Math.max(0, y - 80);
  }
  box.addEventListener("blur", () => { save(); draw(); });
  s.listen(window, "pagehide", save);
  s.add(onSettle(save)); s.add(onPlan(draw)); s.add(draft.on(WS, (d, o) => { if (o !== "films-raw") draw(); }));
  draw();
  return { unmount() { save(); s.end(); el.replaceChildren(); } };
}
