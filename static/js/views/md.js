// #/md: 分鏡 md. Load or build a storyboard, choose and edit blocks, render the film.
import { t } from "../core/i18n.js";
import { s2t } from "../core/s2t.js";
import * as draft from "../core/draft.js";
import { go } from "../core/router.js";
import { sheet, menu, toast } from "../core/ui.js";
import { mountStage } from "../gen/stage.js";
import { mountTimeline } from "../gen/timeline.js";
import { E, put, btn, seg, fld, scope, hint, errText, errorBox, findingList, spinner, dropZone, pickFile, secs, ensureCss } from "../films/util.js";
import { icon } from "../films/icons.js";
import * as md from "../films/plan.js";
import { mountBlocks } from "../films/blocks.js";
import { mountBlockEditor, mountHeaderEditor, mountRaw } from "../films/editor.js";
import { mountMode, mountSettings, mountMedia, panel, reveal } from "../films/setup.js";
import { mountJoin, mountBar, mountJobLine } from "../films/run.js";
import { followJob } from "../films/states.js";
import { ranges, isUnwritten } from "../films/doc.js";

const WS = "md";
const PANES = ["blocks", "media", "settings"];

export function mount(el) {
  ensureCss();
  const outer = scope();
  let inner = null, has = null;
  const head = E("header", null, E("h1", { class: "vh", text: t("films.md.title") }), E("p", { class: "vs", text: t("films.md.sub") }));
  const body = E("div");
  el.append(E("div", { class: "fm-view" }, head, body));

  const loading = async (fn) => { try { return await fn(); } catch (e) { toast(errText(e), { kind: "error" }); return false; } };
  const files = (list) => loading(() => md.readFile(list[0]));
  const choose = async () => { const f = await pickFile(".md,.markdown,.txt"); if (f.length) files(f); };

  function paste() {
    const box = E("textarea", { class: "area fm-raw", rows: 14, "aria-label": t("films.md.paste"), placeholder: "===== FEIHOU_SHOT 01 =====\n@range 00:00.00-00:05.00\n…" });
    sheet({ title: t("films.md.paste"), body: E("div", { class: "fm-stack" }, hint(t("films.md.paste_hint")), box), wide: true,
      buttons: [{ id: "cancel", label: t("films.cancel"), kind: "ghost" }, { id: "ok", label: t("films.md.paste_ok"), kind: "primary", run: () => md.loadText(box.value, "") }] });
  }
  const create = () => loading(() => md.createNew(draft.get(WS).form.ratio !== "auto" && draft.get(WS).form.ratio !== "custom" ? draft.get(WS).form.ratio : "16:9"));

  function draw() {
    const now = !!draft.get(WS).form.md.text;
    if (now === has) return;
    has = now;
    if (inner) inner.end();
    inner = scope();
    put(body);
    if (now) film(inner); else start();
  }

  function start() {
    const zone = E("div", { class: "fm-drop", role: "group", "aria-label": t("films.md.load") }, icon("doc", 30), E("b", { text: t("films.md.drop") }), E("span", { text: t("films.md.drop_hint") }),
      E("div", { class: "row fm-center" }, btn(t("films.md.choose"), choose, { kind: "", ic: "upload" }), btn(t("films.md.paste"), paste, { kind: "ghost", ic: "paste" }), btn(t("films.md.new"), create, { kind: "ghost", ic: "plus" })));
    dropZone(zone, { onFiles: files, onText: (s) => loading(() => md.loadText(s, "")) });
    const way = (ic, title, text, route) => E("button", { type: "button", class: "fm-way", on: { click: () => go(route) } }, icon(ic, 24), E("span", null, E("b", { text: title }), E("span", { text })));
    put(body, zone, E("h2", { class: "fm-h2", text: t("films.md.other_ways") }), E("div", { class: "fm-ways" },
      way("book", t("films.story.title"), t("films.md.way_story"), "story"), way("swap", t("films.rfilm.title"), t("films.md.way_rfilm"), "rfilm"), way("box", t("films.packs.title"), t("films.md.way_packs"), "packs")));
  }

  function film(s) {
    // toolbar
    const name = E("b", { class: "fm-fname" }), meta = E("span", { class: "hint" });
    const more = btn(t("films.md.change"), (ev) => menu(ev.currentTarget, [
      { id: "file", label: t("films.md.choose_file"), run: choose }, { id: "paste", label: t("films.md.paste"), run: paste }, { id: "new", label: t("films.md.new"), run: create }]), { ic: "swap" });
    const bar = E("div", { class: "fbar fm-top" }, icon("doc", 20), E("div", { class: "fm-grow" }, name, meta), more,
      btn(t("films.md.export"), () => md.exportMd(), { ic: "download" }), btn(t("films.md.leave"), () => loading(() => md.leave()), { ic: "exit" }));
    dropZone(bar, { onFiles: files });

    // panes on narrow screens
    const tabs = E("div", { class: "tabs fm-tabs", role: "tablist", "aria-label": t("films.md.title") });
    const root = E("div", { class: "fm-film" });
    const tabEls = PANES.map((p) => { const b = E("button", { type: "button", class: "tab", role: "tab", on: { click: () => pane(p) } }, t(`films.pane.${p}`)); tabs.append(b); return b; });
    function pane(p) { root.dataset.pane = p; PANES.forEach((x, i) => { tabEls[i].classList.toggle("on", x === p); tabEls[i].setAttribute("aria-selected", String(x === p)); }); }

    // centre
    const jobline = E("div", { hidden: true }), stageBox = E("div", { class: "fm-stage", hidden: true });
    const trouble = E("div", { "aria-live": "polite" });
    const render = seg([["blocks", t("films.render.blocks")], ["whole", t("films.render.whole")]], draft.get(WS).form.md.render, (v) => draft.patch(WS, "form.md.render", v, "films"), { label: t("films.render.title"), small: false });
    const renderHint = hint(""), joinBox = E("div"), wholeBox = E("div");
    const work = E("div", { class: "fm-work" }), listBox = E("div"), sideTabs = E("div", { class: "seg sm fm-seg", role: "tablist", "aria-label": t("films.ed.views") }), editBox = E("div", { class: "fm-edbox" });
    const views = { block: t("films.ed.view_block"), head: t("films.ed.view_head"), raw: t("films.ed.view_raw") };
    let part = null, view = "", editor = null;
    const viewBtns = Object.entries(views).map(([k, label]) => { const b = E("button", { type: "button", role: "tab", on: { click: () => showView(k) } }, label); b._k = k; sideTabs.append(b); return b; });
    function showView(k) {
      if (view === k) return;
      view = k;
      viewBtns.forEach((b) => { b.classList.toggle("on", b._k === k); b.setAttribute("aria-selected", String(b._k === k)); });
      if (part) part.unmount();
      part = null; editor = null;
      const host = E("div");
      put(editBox, host);
      if (k === "block") part = editor = mountBlockEditor(host, { onSelect: (n) => blocks.select(n, true), onBack: () => { work.classList.remove("detail"); const li = work.querySelector(".fm-block.on .fm-bmain"); if (li) li.focus(); } });
      else part = k === "head" ? mountHeaderEditor(host) : mountRaw(host);
      if (editor && blocks.current()) editor.show(blocks.current());
    }
    work.append(listBox, E("div", { class: "fm-detail" }, E("div", { class: "row fm-dtabs" }, sideTabs), editBox));
    const blocks = mountBlocks(listBox, { ws: WS, onSelect: (n) => { showView("block"); editor.show(n); work.classList.add("detail"); if (window.matchMedia("(max-width:860px)").matches) work.scrollIntoView({ block: "start" }); } });
    s.add(blocks); s.add(() => part && part.unmount());

    // side
    const modeBox = E("div"), mediaBox = E("div"), timeBox = E("div"), setBox = E("div", { class: "fm-pset" });
    s.add(mountMode(modeBox, { ws: WS }));
    s.add(mountMedia(mediaBox, { ws: WS, kinds: ["image", "video", "audio"], roles: false }));
    s.add(mountSettings(setBox, { ws: WS, groups: ["common", "window", "sampling", "output", "advanced", "face"] }));
    let line = null;
    const timeline = () => {
      const want = !!draft.get(WS).cards["video:1"] && ["multi", "replace"].includes(draft.get(WS).form.mode);
      if (want && !line) line = mountTimeline(timeBox, { ws: WS, card: "video:1" });
      if (!want && line) { line.unmount(); line = null; put(timeBox); }
      timeBox.hidden = !want;
    };
    s.add(() => line && line.unmount());

    const barBox = E("div");
    root.append(
      E("div", { class: "fm-pblocks" }, jobline, stageBox, trouble,
        E("section", { class: "panel" }, E("div", { class: "fm-g2 fm-runopts" }, E("div", null, fld(t("films.render.title"), render.el, { field: "form.md.render" }), renderHint), joinBox), wholeBox),
        E("section", { class: "panel fm-list-panel", "data-field": "form.md" }, work), timeBox),
      E("div", { class: "fm-side" }, E("div", { class: "fm-pmedia" }, E("section", { class: "panel" }, modeBox), panel(t("films.set.media"), t("films.set.media_md"), mediaBox)), setBox));
    put(body, bar, tabs, root, barBox);
    pane("blocks");
    showView("block");
    s.add(mountJoin(joinBox, { ws: WS }));
    const go_ = s.add(mountBar(barBox, { ws: WS, reason, title: () => title(), before: md.settle }));
    const jobLine = s.add(mountJobLine(jobline, { ws: WS }));

    // newest job of this md
    let stage = null, staged = "";
    const job = followJob("md", (row) => {
      jobLine.set(row);
      const id = row ? row.id : "";
      if (id === staged) return;
      staged = id;
      if (stage) stage.unmount();
      stage = null;
      stageBox.hidden = !id;
      put(stageBox);
      if (id) stage = mountStage(stageBox, { ws: WS, jobId: id });
    });
    s.add(() => { job.end(); if (stage) stage.unmount(); });

    const title = () => draft.get(WS).title || (md.getPlan().plan && md.getPlan().plan.doc.title) || draft.get(WS).form.md.name.replace(/\.(md|markdown|txt)$/i, "");
    /** The errors to repair, and the blocks that only wait for their prompt. */
    const sorted = (p) => ({ errors: p.doc.errors.filter((x) => !isUnwritten(p.doc, x.block, x.line)), open: p.doc.errors.filter((x) => isUnwritten(p.doc, x.block, x.line)).map((x) => x.block) });
    function reason() {
      const d = draft.get(WS), p = md.getPlan().plan;
      if (d.film.picks && !d.film.picks.length) return t("films.why.none");
      if (p && !p.doc.blocks.length) return t("films.why.no_blocks");
      if (p && p.doc.errors.length) { const x = sorted(p); return x.errors.length ? t("films.why.md_errors") : t("films.why.no_prompt", { list: ranges(x.open) }); }
      return "";
    }

    function info() {
      const d = draft.get(WS), st = md.getPlan(), p = st.plan;
      name.textContent = d.form.md.name || (p && p.doc.title) || t("films.md.unnamed");
      meta.textContent = p ? t("films.md.meta", { n: p.doc.blocks.length, len: secs(p.seconds) }) + (st.loading ? " · " + t("films.checking") : "") : "";
      const whole = d.form.md.render === "whole";
      render.set(d.form.md.render);
      renderHint.textContent = t(whole ? "films.render.whole_hint" : "films.render.blocks_hint");
      put(wholeBox, whole && p && p.whole ? windowMap(p) : null);
      const list = [];
      if (st.error) list.push(errorBox(st.error, () => md.refreshPlan()));
      else if (!p) list.push(spinner(t("films.md.reading")));
      if (p) {
        const lineOf = (x) => (typeof x === "string" ? Number((/第\s*(\d+)\s*行/.exec(x) || [])[1]) : x.line) || -1;
        const seen = new Set(p.doc.errors.map((x) => x.line || 0));          // the plugin repeats what our own check found on a line
        const { errors, open } = sorted(p), errs = [...errors.map((x) => ({ ...x, level: "error" })), ...((p.plugin && p.plugin.errors) || []).filter((x) => !seen.has(lineOf(x))).map((x) => (typeof x === "string" ? { text: s2t(x), level: "error" } : { ...x, level: "error" }))];
        if (errs.length) list.push(E("section", { class: "panel fm-trouble" }, E("h3", { text: t("films.md.errors") }), findingList(errs, (f) => { if (f.block && blocks) { blocks.select(f.block, true); showView("block"); editor.show(f.block); work.classList.add("detail"); } else showView("raw"); }),
          E("div", { class: "row" }, btn(t("films.md.fix_raw"), () => { showView("raw"); work.classList.add("detail"); }, { ic: "pen" }))));
        if (open.length) list.push(E("p", { class: "hint", text: t("films.md.no_prompt", { list: ranges(open) }) }));
        const soft = [...p.doc.warnings.map((x) => ({ ...x, level: "warn" })), ...(p.issues || []).filter((x) => !x.block).map((x) => ({ ...x, line: null })), ...((p.plugin && p.plugin.skipped) || []).filter((x) => whole || !/^@relay/.test(typeof x === "string" ? x : x.text || "")).map((x) => ({ text: s2t(typeof x === "string" ? x : x.text), level: "info" }))];
        if (soft.length) list.push(E("details", { class: "panel fm-fold", open: soft.some((x) => x.level === "block") || soft.length < 4 }, E("summary", { text: t("films.md.notes", { n: soft.length }) }), findingList(soft)));
        if (p.plugin && !p.plugin.checked) list.push(hint(t("films.md.not_checked")));
        job.key(p.md_key);
      }
      const sig = JSON.stringify([st.error && st.error.message, !p, p && [p.doc.errors, p.doc.warnings, p.issues, p.plugin], whole]);
      if (trouble._sig !== sig) { trouble._sig = sig; put(trouble, list); }
      const mode = md.takePreselect();
      if (mode && d.form.mode !== mode) { draft.patch(WS, "form.mode", mode, "films"); toast(t("films.md.swap_mode"), { kind: "info" }); }
      timeline();
      go_.draw();
    }
    s.add(md.onPlan(info));
    s.add(draft.on(WS, info));
    s.listen(window, "h3:focus", (ev) => {
      const x = ev.detail || {};
      if (x.ws !== WS) return;
      const f = String(x.field || "");
      if (/^cards\./.test(f) || f === "form.mode") pane("media");
      else if (/^(form\.md|film)\b/.test(f) || !f) {
        pane("blocks");
        if (x.block) { showView("block"); editor.show(Number(x.block)); work.classList.add("detail"); } else if (f === "form.md.text") { showView("raw"); work.classList.add("detail"); }
      } else pane("settings");
      reveal(root, f);
    });
    info();
  }

  outer.add(draft.on(WS, draw));
  draw();
  return { unmount() { if (inner) inner.end(); outer.end(); el.replaceChildren(); }, update() {} };
}

/** Which block feeds which window of a film rendered in one go. */
function windowMap(p) {
  const w = p.whole, total = w.owner.length || 1;
  const tone = (n) => ((n - 1) % 6) + 1;
  return E("div", { class: "fm-whole" }, E("p", { class: "hint", text: t("films.whole.text", { f: w.frames, n: w.windows }) }),
    E("div", { class: "fm-winmap", role: "img", "aria-label": w.owner.map((n, i) => t("films.whole.pair", { w: i + 1, n })).join("，"), style: { "--n": total } }, w.owner.map((n, i) => E("span", { class: `t${tone(n)}`, title: t("films.whole.pair", { w: i + 1, n }) }, String(n)))),
    w.unused.length ? E("p", { class: "fm-warn", text: t("films.whole.unused", { list: ranges(w.unused) }) }) : null,
    w.windows === 1 && p.doc.blocks.length > 1 ? E("p", { class: "fm-warn", text: t("films.whole.one") }) : null, badgeNote(p));
}
function badgeNote(p) {
  const own = p.doc.blocks.filter((b) => !b.passthrough), some = own.some((b) => b.pictures !== null), all = own.every((b) => b.pictures !== null);
  return some && !all ? E("p", { class: "fm-warn", text: t("films.whole.pictures") }) : null;
}

