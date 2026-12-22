// Replacement film: settings form and the confirmation of blocks and roles.
import { t } from "../core/i18n.js";
import { s2t } from "../core/s2t.js";
import { fileUrl } from "../core/api.js";
import * as draft from "../core/draft.js";
import { ask, sheet, toast, menu } from "../core/ui.js";
import { mountTimeline } from "../gen/timeline.js";
import { E, put, btn, badge, fld, select, tick, toggle, input, area, seg, hint, thumb, cardList, secs, clock, parseClock, findingList, keepFocus } from "./util.js";
import { icon } from "./icons.js";
import { mountMedia, mountSettings, panel, reveal } from "./setup.js";
import { pictureToggle } from "./editor.js";

const WS = "rfilm";
const PROFILES = ["auto", "swap.short", "swap.long", "swap.dance"];
const FPS = 24;

/** A film without a title gets the name of the clip. */
export function replaceFill(d) { d.title = d.title.trim() || ((d.cards["video:1"] || {}).name || "").replace(/\.[^.]+$/, ""); }

export function replaceSetup(el, s) {
  const d = () => draft.get(WS), film = () => d().film_in || {};
  const video = E("div"), line = E("div", { class: "fm-gap" }), people = E("div", { class: "fm-newpeople" }), setBox = E("div", { class: "fm-pset" });
  const long = seg([["segment", t("films.rfilm.long_segment")], ["split", t("films.rfilm.long_split")]], film().long_take, (v) => draft.patch(WS, "film_in.long_take", v, "films"), { label: t("films.rfilm.long") });
  const merge = toggle(t("films.rfilm.merge"), film().merge_short, (on) => draft.patch(WS, "film_in.merge_short", on, "films"), { "data-field": "film_in.merge_short" });
  const dance = toggle(t("films.rfilm.dance"), d().ai.dance, (on) => draft.patch(WS, "ai.dance", on, "films"));
  const mouth = seg([["source", t("films.rfilm.mouth_source")], ["closed", t("films.rfilm.mouth_closed")]], d().ai.mouth, (v) => draft.patch(WS, "ai.mouth", v, "films"), { label: t("films.rfilm.mouth") });
  const wish = area(d().ai.wish, (v) => draft.patch(WS, "ai.wish", v, "films"), { rows: 3, placeholder: t("films.rfilm.wish_ph"), label: t("films.story.wish") });
  const title = input(d().title, (v) => draft.patch(WS, "title", v, "films"), { placeholder: t("films.story.title_ph"), maxlength: 80 });
  put(el, E("div", { class: "fm-setup" }, panel(t("films.rfilm.video"), t("films.rfilm.video_hint"), video, line),
      panel(t("films.rfilm.people"), t("films.rfilm.people_hint"), people),
      panel(t("films.rfilm.options"), "", E("div", { class: "fm-stack" }, fld(t("films.story.wish"), wish), dance,
        E("div", { class: "fm-g2" }, fld(t("films.rfilm.mouth"), mouth.el), fld(t("films.story.name"), title)),
        E("details", { class: "fm-more" }, E("summary", { text: t("films.rfilm.cutting") }), E("div", { class: "fm-stack" }, fld(t("films.rfilm.long"), E("div", null, long.el, hint(t("films.rfilm.long_hint"))), { field: "film_in.long_take" }), merge)))),
    setBox));
  s.add(mountMedia(video, { ws: WS, kinds: ["video"], roles: false, max: { video: 1 } }));
  s.add(mountMedia(people, { ws: WS, kinds: ["image"], roles: true }));
  s.add(mountSettings(setBox, { ws: WS, groups: ["common", "sampling", "output"], fold: true }));
  let tl = null;
  function draw(x, origin) {
    const want = !!d().cards["video:1"];
    if (want && !tl) tl = mountTimeline(line, { ws: WS, card: "video:1" });
    if (!want && tl) { tl.unmount(); tl = null; put(line); }
    video.classList.toggle("fm-hastl", want); line.hidden = !want;
    if (origin === "films") return;
    long.set(film().long_take); merge.box.checked = film().merge_short; dance.box.checked = d().ai.dance; mouth.set(d().ai.mouth); wish.set(d().ai.wish); title.set(d().title);
  }
  s.add(draft.on(WS, draw));
  s.add(() => tl && tl.unmount());
  s.listen(window, "h3:focus", (ev) => { if (ev.detail && ev.detail.ws === WS) reveal(el, ev.detail.field); });
  draw();
  return {
    reason() {
      const c = d().cards, miss = [];
      if (!c["video:1"]) miss.push(t("films.rfilm.video"));
      else if (c["video:1"].gone) return t("films.why.gone");
      if (!cardList(c).length) miss.push(t("films.rfilm.people"));
      return miss.length ? t("films.why.missing", { list: miss.join("、") }) : "";
    },
  };
}

// ------------------------------------------------------------------ question: blocks and roles

const r3 = (x) => Math.round(x * 1000) / 1000;
const snap = (x) => r3(Math.round(x * FPS) / FPS);

/** When somebody comes into the picture or leaves it: [{at, out}], read from the remark of the analysis. */
const moves = (note) => [...String(note || "").matchAll(/人物約在 ([\d.]+) 秒([入出])畫/g)].map((m) => ({ at: Number(m[1]), out: m[2] === "出" }));

export function askBlocks(el, { job, data, changed, morePictures }) {
  let { blocks } = data;
  const { roles } = data;
  const span = (b) => `${b.start}|${b.end}`;
  // what the analysis remarked on a block travels in its note; only what the user writes there goes to the AI
  const tips = new Map((job.ask.data.blocks || []).filter((b) => b.note).map((b) => [span(b), b.note])), known = new Set(tips.values());
  const asked = JSON.stringify((job.ask.data.blocks || []).map((b) => [b.start, b.end]));
  const cards = job.input.draft.cards || {}, source = cards["video:1"], nums = cardList(cards).map((x) => x[1]);
  const offset = (source && source.trim && source.trim[0]) || 0, total = data.seconds || (blocks.length ? blocks[blocks.length - 1].end : 0);
  let current = blocks.length ? blocks[0].n : 0, stopAt = 0, notes = [];

  // one player for the source; it plays exactly one block
  const video = E("video", { playsInline: true, preload: "metadata", controls: true, class: "fm-video" });
  if (source) video.src = fileUrl(source.file);
  const caption = E("p", { class: "hint" });
  video.addEventListener("timeupdate", () => { if (stopAt && video.currentTime >= stopAt) { video.pause(); stopAt = 0; } });
  video.addEventListener("error", () => { caption.textContent = t("films.ask.no_play"); });
  function play(b, start = true) {
    current = b.n; mark();
    if (!source) return;
    stopAt = start ? offset + b.end - 0.02 : 0;
    const at = offset + b.start + 0.01;
    try { video.currentTime = at; } catch { video.addEventListener("loadedmetadata", () => { video.currentTime = at; }, { once: true }); }
    caption.textContent = `${t("films.piece_n", { n: b.n })} · ${clock(b.start, 2)} – ${clock(b.end, 2)}`;
    if (start) video.play().catch(() => { /* the user can press play */ });
  }

  const strip = E("div", { class: "fm-strip" }), roleBox = E("div"), list = E("div", { class: "fm-fblocks" }), moved = E("p", { class: "fm-warn", role: "status" }), sum = E("p", { class: "hint", role: "status" });
  const allSwap = btn(t("films.ask.all_swap"), () => all("swap"));
  const upd = () => { status(); drawStrip(); changed(); };
  const again = () => JSON.stringify(blocks.map((b) => [b.start, b.end])) !== asked;
  const ready = (id) => roles.some((r) => r.id === id && r.cards.length && !r.keep);
  const canSwap = (b) => b.roles.some(ready);
  const person = (id) => t("films.ask.person_n", { n: roles.findIndex((r) => r.id === id) + 1 });
  function status() {
    const again_ = again();
    moved.textContent = again_ ? t("films.ask.moved") : ""; moved.hidden = !again_;
    const swap = blocks.filter((b) => b.action === "swap").length, keep = blocks.length - swap;
    sum.textContent = [t("films.ask.sum_all", { n: blocks.length, len: secs(total) }), swap && t("films.ask.sum_swap", { n: swap }), keep && t("films.ask.sum_keep", { n: keep })].filter(Boolean).join("，");
    allSwap.disabled = !blocks.some(canSwap);
  }
  function mark() { for (const x of [...strip.children, ...list.children]) x.classList.toggle("on", Number(x.dataset.n) === current); }

  function drawStrip() {
    put(strip, blocks.map((b) => E("button", { type: "button", class: `fm-piece ${b.action}`, data: { n: b.n }, style: { flexGrow: Math.max(0.2, b.end - b.start) }, title: `${t("films.piece_n", { n: b.n })} · ${secs(b.end - b.start)}`,
      on: { click: () => { play(b, false); const x = list.querySelector(`[data-n="${b.n}"]`); if (x) x.scrollIntoView({ block: "nearest", behavior: "smooth" }); } } }, thumb(b.thumb, { w: 320 }), E("b", { text: String(b.n) }), E("i", { text: t(b.action === "swap" ? "films.ask.swap" : "films.ask.keep") }))));
    mark();
  }

  // roles
  /** The blocks of a person follow the choice: replaced once there is a picture, kept when nobody in them is replaced any more. */
  const follow = (r) => {
    for (const b of blocks) if (b.roles.includes(r.id)) { if (ready(r.id)) b.action = "swap"; else if (!canSwap(b)) b.action = "keep"; }
    drawBlocks();
  };
  const drawRoles = () => keepFocus(roleBox, paintRoles);
  function paintRoles() {
    put(roleBox, roles.length ? roles.map((r) => {
      const pics = E("div", { class: "fm-pics" });
      const more = E("button", { type: "button", class: "fm-pick fm-add", title: t("films.ask.more_title"), on: { click: morePictures } }, E("span", { class: "fm-thumb" }, icon("plus", 20)), E("span", { text: t("films.ask.add_cards") }));
      const drawPics = () => put(pics, nums.map((n) => pictureToggle(n, cards, !r.keep && r.cards.includes(`image:${n}`), (on) => { const key = `image:${n}`; r.cards = r.keep ? [key] : on ? [...r.cards, key] : r.cards.filter((x) => x !== key); r.keep = false; follow(r); drawRoles(); upd(); })), more);
      drawPics();
      const none = !r.keep && !r.cards.length;
      return E("div", { class: "fm-role" + (r.keep ? " off" : ""), data: { row: r.id } }, thumb(r.thumb, { w: 320 }), E("div", { class: "fm-grow" }, E("div", { class: "row" }, E("b", { text: person(r.id) }), E("span", { class: "fm-grow", text: s2t(r.look) }), E("span", { class: "hint", text: t("films.ask.in_blocks", { list: (r.blocks || []).join("、") }) })),
        E("span", { class: "flabel", text: t("films.ask.role_cards") }), pics, tick(t("films.ask.role_keep"), !!r.keep, (on) => { r.keep = on; follow(r); drawRoles(); upd(); }), none ? E("p", { class: "fm-warn", text: t("films.ask.role_none") }) : !r.cards.length ? hint(t("films.ask.role_kept")) : null));
    }) : hint(t("films.ask.no_roles")));
  }

  // cuts
  const renum = () => { blocks = blocks.map((b, i) => ({ ...b, n: i + 1 })); };
  function boundary(i, value) {
    const a = blocks[i], b = blocks[i + 1], at = value === null ? null : snap(value);
    if (at === null || at - a.start < 0.2 || b.end - at < 0.2) return false;
    a.end = at; b.start = at;
    return true;
  }
  function join(i) {
    const a = blocks[i], b = blocks[i + 1];
    blocks.splice(i, 2, { ...a, end: b.end, roles: [...new Set([...a.roles, ...b.roles])], action: a.action === "swap" || b.action === "swap" ? "swap" : "keep", flags: [] });
    renum(); drawBlocks(); upd();
  }
  function cutAt(i, at) {
    const b = blocks[i], x = snap(at);
    if (x - b.start < 0.2 || b.end - x < 0.2) return false;
    blocks.splice(i, 1, { ...b, end: x, flags: [] }, { ...b, start: x, flags: [], note: "" });
    renum(); drawBlocks(); upd();
    return true;
  }
  /** Moves inside a block that a cut could separate. */
  const between = (b) => moves(tips.get(span(b))).filter((m) => m.at > b.start + 0.2 && m.at < b.end - 0.2);
  async function cut(i, anchor) {
    const b = blocks[i], inside = (data.cuts || []).filter((c) => c.t > b.start + 0.2 && c.t < b.end - 0.2).slice(0, 8), here = video.currentTime - offset;
    const other = async () => {
      const a = await ask({ title: t("films.ed.split_q"), body: t("films.ed.split_body", { a: clock(b.start, 2), b: clock(b.end, 2) }), input: { value: clock((b.start + b.end) / 2, 2) }, buttons: [{ id: "cancel", label: t("films.cancel"), kind: "ghost" }, { id: "ok", label: t("films.ed.split"), kind: "primary" }] });
      if (a && (parseClock(a.value) === null || !cutAt(i, parseClock(a.value)))) toast(t("films.ed.split_bad"), { kind: "error" });
    };
    menu(anchor, [...between(b).map((m, k) => ({ id: `m${k}`, label: t(m.out ? "films.ask.cut_out" : "films.ask.cut_in", { t: clock(m.at, 2) }), run: () => cutAt(i, m.at) })), ...inside.map((c, k) => ({ id: `c${k}`, label: t(c.kind === "suspect" ? "films.ask.cut_suspect" : "films.ask.cut_found", { t: clock(c.t, 2) }), run: () => cutAt(i, c.t) })),
      ...(here > b.start + 0.2 && here < b.end - 0.2 ? [{ id: "here", label: t("films.ask.cut_here", { t: clock(here, 2) }), run: () => cutAt(i, here) }] : []), { id: "own", label: t("films.ask.cut_own"), run: other }]);
  }

  const openWhy = (b) => (b.roles.length ? t("films.ask.block_open", { who: b.roles.map(person).join("、") }) : t("films.ask.block_empty"));
  const drawBlocks = () => keepFocus(list, paintBlocks);
  function paintBlocks() {
    put(list, blocks.map((b, i) => {
      const note = fld(t("films.ask.note"), area(known.has(b.note) ? "" : b.note, (v) => { b.note = v; changed(); }, { rows: 1, placeholder: t("films.ask.note_ph") }));
      const list_ = (out) => (b.action === "swap" ? between(b).filter((m) => m.out === out).map((m) => String(m.at)).join("、") : ""), came = list_(false), left = list_(true);
      // the reasons behind the other tags are in the tag itself
      const tip = [came && t("films.ask.tip_in", { s: came }), left && t("films.ask.tip_out", { s: left }), ...(b.flags || []).filter((x) => x !== "enter").map((x) => t(`films.flag_why.${x}`))].filter(Boolean);
      const tags = [...(b.flags || []).filter((x) => x !== "enter"), came && "in", left && "out"].filter(Boolean);
      const act = seg([["swap", t("films.ask.swap")], ["keep", t("films.ask.keep")]], b.action, (v) => { b.action = v; drawBlocks(); upd(); }, { label: t("films.ask.what") });
      const end = input(clock(b.end, 2), () => {}, { class: "inp fm-clock", inputmode: "decimal", disabled: i === blocks.length - 1, "aria-label": t("films.ed.end") });
      end.addEventListener("change", () => { const ok = boundary(i, parseClock(end.value)); end.classList.toggle("bad", !ok); if (ok) { drawBlocks(); upd(); } });
      const f = notes.filter((x) => x.block === b.n).map((x) => ({ ...x, block: null }));
      return E("article", { class: `fm-fblock ${b.action}`, data: { n: b.n, row: b.n } },
        E("div", { class: "fm-fpic" }, E("button", { type: "button", class: "fm-shotbtn", title: t("films.ask.play"), "aria-label": `${t("films.piece_n", { n: b.n })} ${t("films.ask.play")}`, on: { click: () => play(b) } }, thumb(b.thumb, { w: 320 }), E("i", null, icon("play", 20))),
          b.sheet ? btn(t("films.ask.sheet"), () => sheet({ title: t("films.piece_n", { n: b.n }), wide: true, body: E("img", { class: "fm-sheetimg", src: fileUrl(b.sheet), alt: t("films.ask.sheet") }) }), { ic: "image" }) : null),
        E("div", { class: "fm-stack" }, E("div", { class: "fm-edhead" }, E("b", { text: t("films.piece_n", { n: b.n }) }), E("span", { class: "fm-time", text: `${clock(b.start, 2)} –` }), end, E("span", { class: "hint", text: secs(b.end - b.start) }), tags.map((x) => badge(t(`films.flag.${x}`), "warn"))),
          findingList(f), tip.map((x) => hint(x)), act.el,
          b.action === "swap" ? E("div", { class: "fm-stack" }, fld(t("films.ask.roles"), roles.length ? E("div", { class: "fm-chips" }, roles.map((r) => E("button", { type: "button", class: "fchip" + (b.roles.includes(r.id) ? " on" : ""), "aria-pressed": String(b.roles.includes(r.id)), title: s2t(r.look), data: { role: r.id }, on: { click: () => { b.roles = b.roles.includes(r.id) ? b.roles.filter((x) => x !== r.id) : [...b.roles, r.id]; drawBlocks(); upd(); } } }, person(r.id) + (ready(r.id) ? "" : t("films.ask.stays"))))) : hint(t("films.ask.no_roles"))),
            canSwap(b) ? null : E("p", { class: "fm-warn", text: openWhy(b) }), note,
            E("details", { class: "fm-more", open: b.profile !== "auto" && !!b.profile }, E("summary", { text: t("films.ask.profile") }), select(PROFILES.map((p) => [p, t(`films.profile.${p}`)]), b.profile || "auto", (v) => { b.profile = v; changed(); }, { "aria-label": t("films.ask.profile") }))) : hint(t("films.ask.keep_hint")),
          E("div", { class: "row" }, btn(t("films.ask.cut"), (ev) => cut(i, ev.currentTarget), { ic: "split", disabled: b.end - b.start < 0.4 }), i < blocks.length - 1 ? btn(t("films.ask.merge"), () => join(i), { ic: "merge" }) : null)));
    }));
    mark();
  }

  const all = (v) => { blocks.forEach((b) => { b.action = v === "swap" && !canSwap(b) ? "keep" : v; }); drawBlocks(); upd(); };
  put(el, panel(t("films.ask.role_title"), t("films.ask.role_text"), roleBox), E("section", { class: "panel" }, E("h3", { text: t("films.ask.pieces") }), E("div", { class: "fm-watch" }, E("div", null, video, caption), E("div", null, sum, strip, moved, E("div", { class: "row" }, allSwap, btn(t("films.ask.all_keep"), () => all("keep")))))),
    E("h2", { class: "fm-h2", text: t("films.ask.each") }), list);
  status(); drawStrip(); drawRoles(); drawBlocks();
  /** The same rules as on the server: a moved cut is analysed first, everything else needs somebody to replace. */
  function reason() {
    if (again()) return "";
    const swap = blocks.filter((b) => b.action === "swap"), open = swap.filter((b) => !canSwap(b));
    if (!swap.length) return t(roles.some((r) => ready(r.id)) ? "films.ask.no_swap" : roles.length ? "films.ask.no_picture" : "films.ask.no_roles");
    return open.length ? `${t("films.block_n", { n: open[0].n })}：${openWhy(open[0])}` : "";
  }
  return { value: () => ({ blocks, roles }), reason, label: () => (again() ? t("films.ask.analyse") : ""), findings(x) { notes = x; drawBlocks(); }, unmount() { video.pause(); video.removeAttribute("src"); video.load(); } };
}
