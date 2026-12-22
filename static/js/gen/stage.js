// The stage: guide, source clip, running job with live preview, result with its actions, failure.
import { h, clear, debounce, fmtDate, fmtDur } from "../core/dom.js";
import { has, t } from "../core/i18n.js";
import { get, post, fileUrl, thumbUrl } from "../core/api.js";
import { ask, busy, copy, menu, toast } from "../core/ui.js";
import { icon } from "../core/icons.js";
import * as draft from "../core/draft.js";
import * as events from "../core/events.js";
import * as store from "../core/store.js";
import { go } from "../core/router.js";
import { mountPlayer } from "./player.js";
import { mountLive } from "./live.js";
import {
  ACTIVE, FINISHED, LIMIT, LS, baseName, cardLabel, channel, clock, ensureCss, errText, filled, freeVideo, isRef, jobsOf, num, presetText, refKey, sec,
  setVideo, span, zh,
} from "./util.js";

const GEN = ["multi", "replace", "fl", "t2v"];
const VIEW = `${LS}stageView`;
const readView = () => { try { return localStorage.getItem(VIEW) || ""; } catch { return ""; } };
const saveView = (v) => { try { localStorage.setItem(VIEW, v); } catch { /* private window */ } };
const isActive = (r) => !!r && ACTIVE.includes(r.state);

/** quiet: only runs, results and failures; hidden while there is none, and video 1 stays with its timeline. */
export function mountStage(el, { ws, jobId = "", quiet = false }) {
  ensureCss();
  const bus = channel(ws);
  const offs = [];
  let dead = false;
  let rows = [];          // finished jobs of this workspace, newest first
  let pick = "";          // chosen result, "" = the newest
  let tab = "";           // chosen view, "" = what fits the state
  let part = "";          // chosen piece of a result: "film" or a result uid
  let whole = false;      // the source pane shows all of video 1 with the selection
  let hushed = "";        // failure that was closed
  let lastActive = "";
  let player = null;
  let playerSig = "";
  const details = new Map(); // job id -> {rev, job}
  const loading = new Set();
  const failed = new Map();

  // ---- frame ----
  const badge = h("span", { class: "badge b-mut", role: "status" });
  const title = h("b", { class: "g-name" });
  const tabs = h("div", { class: "seg g-seg g-stagetabs", role: "tablist", "aria-label": t("gen.st.views") });
  const mk = (name, label, run, cls = "iconbtn") => h("button", { type: "button", class: cls, title: label, "aria-label": label, onclick: run }, icon(name, 16));
  const older = mk("prev", t("gen.st.older"), () => step(1));
  const newer = mk("next", t("gen.st.newer"), () => step(-1));
  const count = h("span", { class: "g-pager" });
  const pager = h("div", { class: "g-pagebox" }, older, count, newer);
  const playBox = h("div", { class: "g-playbox", hidden: true });
  const liveBox = h("div", { class: "g-live", hidden: true });
  const under = h("div", { class: "g-liveunder" });
  const white = h("video", { class: "g-livewhite", playsinline: true, loop: true, hidden: true });
  white.muted = true;
  const liveTag = h("span", { class: "g-livetag", hidden: true });
  const liveText = h("div", { class: "g-livetext" }, h("span", { class: "spin" }), h("span"));
  liveBox.append(under, white);
  const live = mountLive(liveBox);
  liveBox.append(liveTag, liveText);
  const other = h("div", { class: "g-other" });
  const view = h("div", { class: "g-stageview" }, playBox, liveBox, other);
  const bar = h("div", { class: "bar", role: "progressbar", "aria-label": t("gen.st.progress"), "aria-valuemin": 0, "aria-valuemax": 100 }, h("i"));
  const progText = h("span", { class: "g-meta" });
  const stop = h("button", { type: "button", class: "btn ghost mini", onclick: () => cancel() }, icon("stop", 14), h("span"));
  const prog = h("div", { class: "g-prog", hidden: true }, bar, h("div", { class: "g-progrow" }, progText, stop));
  const pieces = h("div", { class: "g-pieces", hidden: true, role: "group", "aria-label": t("gen.st.pieces") });
  const caption = h("p", { class: "g-caption", hidden: true });
  const note = h("p", { class: "g-note", hidden: true });
  const actions = h("div", { class: "g-btns g-stageact", hidden: true });
  const root = h("section", { class: "panel g-stage", "aria-label": t("gen.st.title") },
    h("div", { class: "g-stagehead" }, badge, title, tabs, pager), view, prog, pieces, caption, note, actions);
  el.append(root);

  // ---- data ----
  const jobs = () => (jobId ? [store.get("jobs")?.get(jobId)].filter(Boolean) : jobsOf(ws));
  function active() {
    const list = jobs().filter(isActive);
    const run = list.filter((r) => r.state !== "queued").sort((a, b) => (b.started || 0) - (a.started || 0))[0];
    return run || list.sort((a, b) => a.created - b.created)[0] || null;
  }
  const usable = (r) => r.final || (r.done_blocks || []).length;
  const results = () => rows.filter(usable);
  function chosen() {
    const list = results();
    if (jobId) return list[0] || null;
    return list.find((r) => r.id === pick) || list[0] || null;
  }
  const newestEnd = () => rows.filter((r) => FINISHED.includes(r.state)).sort((a, b) => (b.ended || b.created) - (a.ended || a.created))[0] || null;

  function merge(more) {
    const map = new Map(rows.map((r) => [r.id, r]));
    for (const r of more) {
      if (r.ws !== ws || (jobId && r.id !== jobId)) continue;
      const old = map.get(r.id);
      if (!old || (r.rev || 0) >= (old.rev || 0)) map.set(r.id, { ...old, ...r });
    }
    rows = [...map.values()].filter((r) => FINISHED.includes(r.state) || (jobId && (r.done_blocks || []).length)).sort((a, b) => b.created - a.created);
  }
  async function loadRows() {
    try {
      if (jobId) {
        const job = await get(`/api/jobs/${jobId}`);
        if (dead) return;
        details.set(jobId, { rev: job.rev, job });
        merge([{ ...job, done_blocks: (job.results || []).map((r) => r.block).filter(Boolean) }]);
      } else {
        const a = await get(`/api/history?ws=${ws}&limit=60`);
        if (dead) return;
        const keep = new Set([...a.rows.map((r) => r.id), ...jobs().map((r) => r.id)]);
        rows = rows.filter((r) => keep.has(r.id) || r.version);
        merge(a.rows);
      }
      failed.delete("rows");
    } catch (e) { if (!dead) failed.set("rows", e); }
    if (!dead) sync();
  }
  const reload = debounce(loadRows, 300);

  /** Complete job of a row; loaded once per revision. */
  function detail(row) {
    const have = details.get(row.id);
    if ((!have || have.rev < row.rev) && !loading.has(row.id) && !(failed.get(row.id)?.rev === row.rev)) {
      loading.add(row.id);
      get(isActive(row) ? `/api/jobs/${row.id}` : `/api/history/${row.id}`).then((job) => {
        details.set(row.id, { rev: Math.max(job.rev || 0, row.rev || 0), job });
        failed.delete(row.id);
        if (details.size > 30) details.delete(details.keys().next().value);
      }).catch((error) => failed.set(row.id, { rev: row.rev, error })).finally(() => { loading.delete(row.id); if (!dead) sync(); });
      // other seeds of the same settings are one entry in the history
      if (row.versions > 1 && row.group && !row.opened) {
        row.opened = true;
        get(`/api/history?group=${encodeURIComponent(row.group)}&limit=60`).then((a) => {
          if (dead) return;
          merge(a.rows.map((r) => ({ ...r, version: true, opened: true })));
          sync();
        }).catch(() => {});
      }
    }
    return have?.job || null;
  }

  // ---- what to show ----
  function options() {
    const o = [];
    if (active()) o.push("live");
    if (chosen()) o.push("result");
    if (!jobId && !quiet && isRef(draft.get(ws).form.mode) && draft.get(ws).cards["video:1"] && !draft.get(ws).cards["video:1"].gone) o.push("source");
    return o;
  }
  function decide() {
    const o = options();
    if (tab && o.includes(tab)) return tab;
    if (o.includes("live")) return "live";
    const end = newestEnd();
    if (end && end.state === "error" && end.id !== hushed && !pick) return "error";
    return o[0] || "guide";
  }

  /** The result already stands beside its original: then the row below the player holds 只看原片 too. */
  function paired() {
    const row = chosen();
    if (!row || jobId || !isRef(draft.get(ws).form.mode) || !options().includes("source")) return false;
    const job = details.get(row.id)?.job;
    if (!job) return true;
    const all = piecesOf(job);
    const p = all.find((x) => x.id === part) || all[0];
    return !!p && itemsOf(job, p).items.length > 1;
  }
  function jump() {
    const now = decide();
    if (!["result", "source"].includes(now) || !paired()) return null;
    const own = ["source", t("gen.pl.source")];
    const to = (id) => { if (id !== "source") saveView(id); tab = id === "source" ? "source" : "result"; whole = false; sync(); };
    if (now === "result") return { list: [own], on: "", go: to };
    return { list: [["side", t("gen.pl.side")], ["slider", t("gen.pl.slider")], ["single", t("gen.pl.single")], own], on: "source", go: to };
  }
  function setPlayer(sig, items, main, viewMode, onView) {
    playBox.hidden = false;
    if (player && playerSig.split("#")[0] === sig.split("#")[0]) {
      if (playerSig !== sig) player.setItems(items, main);
    } else {
      player?.unmount();
      player = mountPlayer(playBox, { items, main, view: viewMode, onView, jump });
    }
    playerSig = sig;
  }
  function noPlayer() {
    if (player) { player.unmount(); player = null; playerSig = ""; }
    playBox.hidden = true;
  }
  let otherSig = "";
  function showOther(sig, make) {
    other.hidden = false;
    if (sig === otherSig) return;
    otherSig = sig;
    other.replaceChildren(...[make()].flat().filter(Boolean));
  }
  const setText = (n, text) => { if (n.textContent !== text) n.textContent = text; n.hidden = !text; };

  function sync() {
    if (dead || !draft.get(ws)) return;
    const now = decide();
    const act = active();
    root.dataset.now = now;
    root.hidden = quiet && now === "guide" && !failed.get("rows");
    if (act && act.id !== lastActive) { lastActive = act.id; if (tab !== "live") tab = ""; }

    const o = options().filter((id) => id !== "source" || !paired());
    tabs.hidden = o.length < 2;
    const sig = o.join() + now;
    if (tabs.dataset.sig !== sig) {
      tabs.dataset.sig = sig;
      tabs.replaceChildren(...o.map((id) => h("button", {
        type: "button", role: "tab", "aria-selected": id === now, class: id === now ? "on" : "", onclick: () => { tab = id; whole = false; sync(); },
      }, t(`gen.st.${id}`))));
    }
    const list = results();
    pager.hidden = !!jobId || now !== "result" || list.length < 2;
    if (!pager.hidden) {
      const i = list.indexOf(chosen());
      count.textContent = `${i + 1}/${list.length}`;
      newer.disabled = i <= 0;
      older.disabled = i >= list.length - 1;
    }
    if (now !== "live") { liveBox.hidden = true; live.clear(); if (white.getAttribute("src") || !white.hidden) { freeVideo(white); white.hidden = true; } }
    if (now !== "result" && now !== "source") noPlayer();
    if (now === "live" || now === "source") { other.hidden = true; }
    if (now !== "result") { pieces.hidden = true; actions.hidden = true; }
    showProgress(act);
    takeText();
    ({ live: showLive, result: showResult, source: showSource, error: showError, guide: showGuide })[now](act);
  }

  // ---- running job ----
  const WAITS = ["comfy_offline", "foreign", "llm"];
  function stateText(r) {
    if (r.cancel) return t("gen.job.canceling");
    if (WAITS.includes(r.wait)) return t(`gen.wait.${r.wait}`);
    if (r.state === "queued") {
      const order = store.get("order") || [];
      const all = store.get("jobs");
      const at = order.indexOf(r.id);
      const n = at < 0 ? 0 : order.slice(0, at).filter((id) => isActive(all?.get(id))).length;
      return n ? t("gen.job.ahead", { n }) : t("gen.job.queued");
    }
    const p = r.progress;
    if (p?.state === "loading") return t("gen.job.loading");
    if (p?.label) return zh(p.label);
    return t(`gen.job.${r.state}`);
  }
  function showProgress(r) {
    prog.hidden = !r;
    if (!r) { bar.className = "bar"; return; }
    const p = r.progress;
    const total = r.blocks || 1;
    const all = r.kind === "single" ? p?.overall || 0 : ((r.done_blocks || []).length + (p?.overall || 0)) / total;
    const pct = Math.round(Math.min(1, all) * 100);
    const waiting = r.state === "queued" || p?.state === "loading" || (!pct && isActive(r));
    bar.classList.toggle("wait", waiting);
    bar.firstChild.style.width = `${pct}%`;
    if (waiting) bar.removeAttribute("aria-valuenow"); else bar.setAttribute("aria-valuenow", pct);
    const bits = [stateText(r)];
    if (r.kind !== "single" && r.blocks) bits.push(t("gen.job.blocks", { n: (r.done_blocks || []).length, m: r.blocks }));
    if (p?.steps && r.state === "running") bits.push(t("gen.job.stage", { n: p.step, m: p.steps }));
    if (p?.preview?.steps && p.state === "render") bits.push(t("gen.job.step", { n: p.preview.step, m: p.preview.steps }));
    if (p?.detail) bits.push(zh(p.detail));
    if (!waiting) bits.push(`${pct}%`);
    if (r.started) bits.push(t("gen.job.spent", { time: fmtDur((Date.now() - r.started) / 1000) }));
    if (p?.eta_s) bits.push(t("gen.job.eta", { time: fmtDur(p.eta_s) }));
    progText.textContent = bits.join(" · ");
    stop.disabled = !!r.cancel;
    stop.lastChild.textContent = t(r.cancel ? "gen.job.canceling" : r.state === "queued" ? "gen.job.unqueue" : "gen.job.cancel");
  }
  let underSig = "";
  function showLive(r) {
    liveBox.hidden = false;
    badge.className = `badge ${r.wait || r.state === "queued" ? "b-warn" : "b-run"}`;
    badge.textContent = t(r.cancel ? "gen.job.canceling" : `gen.job.${r.state}`);
    setText(title, r.title || "");
    const p = r.progress;
    const pv = p?.preview;
    const on = store.get("settings")?.prefs?.preview !== false;
    if (on && pv?.state === "live") live.set(r.id, pv.tick);
    else if (!pv || pv.state === "none" || !on) live.clear();
    const has = on && pv?.state === "live";
    if (p?.white) { store.set(`g.white.${ws}`, p.white); }
    const clip = !has && p?.white ? p.white : null;
    if (clip) { white.hidden = false; setVideo(white, fileUrl(clip), { prio: 7, onattach: (v) => v.play().catch(() => {}) }); }
    else if (!white.hidden) { freeVideo(white); white.hidden = true; }
    setText(liveTag, has && pv.kind === "linear" ? t("gen.live.rough") : clip ? t("gen.live.white") : "");
    const text = has ? "" : r.state !== "running" ? stateText(r)
      : !on ? t("gen.live.off") : pv?.state === "wait" ? t("gen.live.wait") : pv?.state === "unsupported" ? t("gen.live.unsupported") : stateText(r);
    liveText.lastChild.textContent = text;
    liveText.hidden = !text;
    setText(caption, "");
    setText(note, has && pv.kind === "linear" ? t("gen.live.roughNote") : "");
    // still picture below the preview, so the stage is never an empty box
    const d = draft.get(ws);
    const c = d.cards["video:1"] || d.cards[`image:${d.form.first || 1}`] || null;
    const s = r.thumb ? refKey(r.thumb) : c ? refKey(c.file) : "";
    if (s !== underSig) {
      underSig = s;
      under.replaceChildren(...(s ? [h("img", { alt: "", src: thumbUrl(r.thumb || c.file, 640) })] : []));
    }
  }
  async function cancel() {
    const r = active();
    if (!r) return;
    if (r.state !== "queued") {
      const a = await ask({
        title: t("gen.job.cancelAsk"), body: t("gen.job.cancelText"),
        buttons: [{ id: "cancel", label: t("gen.job.goOn"), kind: "ghost" }, { id: "yes", label: t("gen.job.cancel"), kind: "danger" }],
      });
      if (!a) return;
    }
    await run(stop, () => post(`/api/jobs/${r.id}/cancel`, {}));
    sync();
  }
  /** Runs an action of a button; errors become a toast. */
  async function run(button, fn) {
    try { return await busy(button, fn()); } catch (e) { toast(errText(e), { kind: "error" }); return null; }
  }

  // ---- result ----
  function piecesOf(job) {
    const out = [];
    if (job.kind !== "single" && (job.film?.file || (job.final && job.results.length > 1))) out.push({ id: "film", label: t("gen.st.film"), file: job.film?.file || job.final, film: true });
    const newest = new Map();
    for (const r of job.results || []) newest.set(String(r.block ?? ""), r);
    for (const r of newest.values()) {
      if (r.film && !out.length) out.push({ id: "film", label: t("gen.st.film"), file: r.film, film: true });
      out.push({ id: r.uid, label: r.block ? t("gen.st.block", { n: r.block }) : t("gen.st.clip"), file: r.video, r });
      if (job.kind === "single" && r.compare) out.push({ id: `c:${r.uid}`, label: t("gen.compare"), file: r.compare, r, plain: true });
      if (job.kind === "single" && r.white) out.push({ id: `w:${r.uid}`, label: t("gen.face.clip"), file: r.white, r, plain: true });
    }
    return out;
  }
  function itemsOf(job, p) {
    const main = { file: p.file, kind: "video", caption: "" };
    if (p.film || p.plain) return { items: [main], main: 0 };
    const cap = (x, text) => ({ ...x, caption: text });
    const old = job.draft?.cards || {};
    if (isRef(p.r.mode)) {
      const cur = draft.get(ws).cards["video:1"];
      if (whole && cur && !cur.gone) return { items: [{ file: cur.file, kind: "video", caption: t("gen.st.wholeCap"), offset: span(cur)[0] }, cap(main, t("gen.st.resultCap"))], main: 1 };
      if (p.r.source) return { items: [{ file: p.r.source, kind: "video", caption: t("gen.st.sourceCap"), offset: 0 }, cap(main, t("gen.st.resultCap"))], main: 1 };
      const c = job.kind === "single" ? old["video:1"] : null;
      if (c) return { items: [{ file: c.file, kind: "video", caption: t("gen.st.sourceCap"), offset: c.trim?.[0] || 0 }, cap(main, t("gen.st.resultCap"))], main: 1 };
    }
    if (p.r.mode === "fl") {
      const f = job.draft?.form || {};
      const pic = (n, key) => (old[`image:${n}`] ? [{ file: old[`image:${n}`].file, kind: "image", caption: t(key) }] : []);
      const a = pic(f.first, "gen.first");
      const z = f.last === f.first ? [] : pic(f.last, "gen.last");
      if (a.length || z.length) return { items: [...a, cap(main, t("gen.st.resultCap")), ...z], main: a.length };
    }
    return { items: [main], main: 0 };
  }

  function showResult() {
    const row = chosen();
    const job = detail(row);
    badge.className = `badge ${row.state === "reused" ? "b-mut" : row.state === "done" ? "b-ok" : isActive(row) ? "b-run" : "b-warn"}`;
    badge.textContent = t(`gen.job.${row.state}`);
    setText(title, row.title || "");
    if (!job) {
      noPlayer();
      pieces.hidden = actions.hidden = true;
      setText(caption, "");
      setText(note, "");
      const e = failed.get(row.id);
      showOther(e ? `fail${row.id}` : "load", () => (e ? message("error", t("gen.st.loadFailed"), errText(e.error), [t("gen.retry"), () => { failed.delete(row.id); sync(); }]) : message("", t("gen.loading"), "")));
      return;
    }
    const all = piecesOf(job);
    const p = all.find((x) => x.id === part) || all[0];
    if (!p) { noPlayer(); showOther("nofile", () => message("warn", t("gen.goneLong"), "")); return; }
    other.hidden = true;
    const s = itemsOf(job, p);
    const want = readView() || (window.innerWidth < 700 ? "single" : "side");
    // the same piece keeps its player when only the source pane changes
    setPlayer(`${job.id}/${p.id}#${JSON.stringify(s.items.map((x) => [refKey(x.file), x.offset || 0]))}`, s.items, s.main, want, saveView);

    pieces.hidden = all.length < 2;
    const psig = JSON.stringify([job.id, p.id, all.map((x) => x.id)]);
    if (pieces.dataset.sig !== psig) {
      pieces.dataset.sig = psig;
      pieces.replaceChildren(...all.map((x) => h("button", { type: "button", class: `fchip${x === p ? " on" : ""}`, "aria-pressed": x === p, onclick: () => { part = x.id; sync(); } }, x.label)));
    }
    const r = p.r;
    setText(caption, (r && !p.film ? [r.time ? fmtDate(r.time) : "", t("gen.st.seed", { n: r.seed ?? job.seed }), sec(r.seconds || 0), r.frames ? t("gen.frames", { n: r.frames }) : "", r.size, presetText(r.preset || ""),
      r.elapsed ? t("gen.st.took", { time: fmtDur(r.elapsed) }) : ""] : [fmtDate(job.ended || job.created), t("gen.job.blocks", { n: new Set(job.results.map((x) => x.block)).size, m: row.blocks || job.results.length })]).filter(Boolean).join(" · "));
    setText(note, r?.gone && !p.film ? t("gen.goneLong") : row.state === "reused" ? t("gen.st.reused") : job.film?.state === "error" ? t("gen.st.filmFailed", { text: job.film.error || "" }) : "");
    showActions(row, job, p);
  }

  function step(dir) {
    const list = results();
    const to = list[list.indexOf(chosen()) + dir];
    if (!to) return;
    pick = to.id;
    part = "";
    whole = false;
    tab = "result";
    sync();
  }

  function showActions(row, job, p) {
    actions.hidden = false;
    const sig = JSON.stringify([job.id, job.rev, p.id, p.r?.saved, p.r?.gone, row.rating || 0]);
    if (actions.dataset.sig === sig) return;
    actions.dataset.sig = sig;
    clear(actions);
    const r = p.r;
    const add = (name, label, fn, attrs = {}) => {
      const b = h("button", { type: "button", class: "btn ghost mini", ...attrs }, icon(name, 14), h("span", null, label));
      b.addEventListener("click", () => run(b, async () => fn(b)));
      actions.append(b);
    };
    const gone = !!r?.gone;
    if (!gone) actions.append(h("a", { class: "btn mini", href: fileUrl(p.file, { dl: true, name: baseName(p.file) }), download: baseName(p.file) }, icon("download", 14), h("span", null, t("gen.act.download"))));
    if (row.final) add("star", row.rating ? t("records.rate_n", { n: row.rating }) : t("records.rate"), (b) => rate(b, row));
    if (GEN.includes(ws)) {
      add("restore", t("gen.act.apply"), async () => { const m = await import("../records/actions.js"); await m.reuse(row); }, { title: t("gen.act.applyNote") });
      add("refresh", t("gen.act.again"), async () => { const m = await import("../records/actions.js"); await m.rerun(job.id, "new"); events.poke(); }, { title: t("gen.act.againNote") });
    }
    if (!gone && !p.plain) add("next", t("gen.act.tail"), () => tail(p.file), { title: t("gen.act.tailNote") });
    // what is needed now and then
    const items = [];
    const put = (name, label, fn) => items.push({ id: name, label, icon: name, run: () => run(more, fn) });
    if (GEN.includes(ws)) {
      const seed = r?.seed ?? job.seed;
      put("tag", t("gen.act.seed"), async () => {
        draft.edit(ws, (set) => { set("seed.value", seed); set("seed.mode", "fixed"); }, "stage");
        toast(t("gen.act.seedDone", { n: seed }), { kind: "ok" });
      });
      put("compare", t("gen.act.compare"), async () => {
        const [{ pickJob }, { openCompare }] = await Promise.all([import("../records/picker.js"), import("../records/compare.js")]);
        const x = await pickJob({ title: t("gen.act.comparePick"), exclude: job.id });
        if (x) openCompare(job.id, x.id || x);
      });
    }
    if (r && !p.film && !p.plain && !r.saved && !gone) {
      put("save", t("gen.act.save"), async () => {
        const a = await post(`/api/jobs/${job.id}/save`, { uid: r.uid });
        details.delete(job.id);
        toast(t("gen.act.saved", { path: a.file.path }), { kind: "ok" });
        reload();
      });
    }
    put("history", t("gen.act.open"), async () => go("history", job.id));
    const more = h("button", { type: "button", class: "btn ghost mini g-sq", title: t("records.menu"), "aria-label": t("records.menu"), "aria-haspopup": "menu", onclick: () => menu(more, items) }, icon("dots", 15));
    actions.append(more);
  }

  /** The same 1 to 5 as on the history page. */
  function rate(b, row) {
    menu(b, [5, 4, 3, 2, 1, 0].map((n) => ({
      id: String(n), label: n ? t("records.rate_item", { n, word: t(`records.rate_${n}`) }) : t("records.rate_none"),
      icon: n && n === row.rating ? "check" : undefined, disabled: !n && !row.rating,
      run: () => run(b, async () => {
        const m = await import("../records/actions.js");
        const res = await m.setMeta(row.id, { rating: n });
        if (!res) return;
        merge([{ ...row, ...res }]);
        sync();
        const job = details.get(row.id)?.job;
        if (n && !(job?.note || "").trim()) toast(t("records.rate_why", { n }), { kind: "ok", action: { label: t("records.rate_write"), run: () => go("history", row.id) } });
      }),
    })));
  }

  /** 一鍵全自動 works on a copy of the form. Its text comes into the empty prompt box, or the page would look unfinished. */
  let filling = false;
  async function takeText() {
    const d = draft.get(ws);
    if (filling || jobId || !GEN.includes(ws) || d.form.prompt.trim() || !d.ai.wish.trim()) return;
    const key = `${LS}autoText.${ws}`;
    let last = 0;
    try { last = Number(localStorage.getItem(key)) || 0; } catch { /* private window */ }
    const row = [...jobs(), ...rows].filter((r) => r.item && r.created > last).sort((a, b) => b.created - a.created)[0];
    const job = row && detail(row);
    if (!job?.prompt?.job || job.draft.ai.wish.trim() !== d.ai.wish.trim()) return;
    filling = true;
    try {
      await draft.flush(ws);
      if (!dead && !draft.get(ws).form.prompt.trim()) {
        await draft.apply(ws, { prompt_job: job.prompt.job });
        toast(t("gen.autoText"), { kind: "ok" });
      }
    } catch { /* the text is also in 生成清單 */ }
    try { localStorage.setItem(key, String(row.created)); } catch { /* private window */ }
    filling = false;
  }

  /** 尾幀接續: the last picture becomes the first frame of 首尾幀. */
  async function tail(file) {
    const a = await post("/api/assets/frame", { file, t: "last" });
    const before = draft.get("fl");
    let n = 1;
    while (n <= LIMIT.image && before.cards[`image:${n}`]) n++;
    if (n > LIMIT.image) n = before.form.last === 1 ? 2 : 1;
    await draft.setCard("fl", `image:${n}`, a, t("gen.act.tailName"));
    draft.edit("fl", (set) => { set("form.first", n); set("form.last", before.form.last === n ? 0 : before.form.last); }, "stage");
    go("gen", { mode: "fl" });
    toast(t("gen.act.tailDone", { n }), { kind: "ok", ms: 9000, action: { label: t("gen.undo"), run: () => draft.replace("fl", before, "undo") } });
  }

  // ---- source, failure, guide ----
  function showSource() {
    const c = draft.get(ws).cards["video:1"];
    const [a, b] = span(c);
    badge.className = "badge b-mut";
    badge.textContent = t("gen.st.source");
    setText(title, c.name);
    setPlayer(`source/${refKey(c.file)}`, [{ file: c.file, kind: "video", caption: "" }], 0, "single");
    setText(caption, t("gen.st.selection", { a: clock(a), b: clock(b), n: num(b - a, 1) }));
    setText(note, "");
  }
  function message(kind, head, text, action) {
    return h("div", { class: `empty${kind === "error" ? " bad" : ""}` }, kind ? icon(kind, 28) : h("span", { class: "spin" }), h("b", null, head), text ? h("span", null, text) : null,
      action ? h("button", { type: "button", class: "btn ghost mini", onclick: action[1] }, action[0]) : null);
  }
  function showError() {
    const row = newestEnd();
    const job = detail(row);
    const e = job?.error || row.error || {};
    badge.className = "badge b-err";
    badge.textContent = t("gen.job.error");
    setText(title, row.title || "");
    setText(caption, "");
    setText(note, "");
    showOther(`err${row.id}/${!!job}`, () => {
      const b = (name, label, fn) => {
        const x = h("button", { type: "button", class: "btn ghost mini" }, icon(name, 14), h("span", null, label));
        x.addEventListener("click", () => run(x, async () => fn()));
        return x;
      };
      const raw = e.raw ? h("details", { class: "g-raw" }, h("summary", null, t("gen.err.raw")), h("pre", { class: "g-pre" }, e.raw)) : null;
      return h("div", { class: "empty bad g-error", role: "alert" }, icon("error", 28),
        h("b", null, `${e.block ? `${t("gen.blockN", { n: e.block })} ` : ""}${e.title || t("gen.err.task")}`), e.advice ? h("span", null, e.advice) : null, raw,
        h("div", { class: "g-btns" },
          GEN.includes(ws) ? b("refresh", t("gen.act.retry"), async () => { const m = await import("../records/actions.js"); await m.rerun(row.id, "same"); events.poke(); }) : null,
          e.raw ? b("copy", t("gen.err.copy"), async () => { toast(t(await copy(e.raw) ? "gen.copied" : "gen.copyFailed"), { kind: "info" }); }) : null,
          b("history", t("gen.act.open"), () => go("history", row.id)),
          b("close", t("gen.close"), () => { hushed = row.id; sync(); })));
    });
  }
  function showGuide() {
    const d = draft.get(ws);
    const mode = d.form.mode;
    badge.className = "badge b-mut";
    badge.textContent = t("gen.st.ready");
    setText(title, "");
    setText(caption, "");
    const e = failed.get("rows");
    setText(note, e ? t("gen.st.rowsFailed", { text: errText(e) }) : "");
    if (!e && GEN.includes(ws)) {
      setText(note, mode === "replace" && !d.cards["video:1"] && filled(d, ["image"]).length ? t("gen.next.source")
        : filled(d, ["image"]).length && !d.form.prompt.trim() && !d.ai.wish.trim() ? t("gen.next.prompt") : "");
    }
    if (jobId) { showOther("wait", () => message("", t("gen.loading"), "")); return; }
    const f = d.form;
    const pics = mode === "fl" ? [["first", f.first], ["last", f.last]].filter((x) => d.cards[`image:${x[1]}`]).map(([k, n]) => [`image:${n}`, t(`gen.${k}`)])
      : isRef(mode) ? filled(d, ["image"]).slice(0, 4).map((k) => [k, cardLabel(k)]) : [];
    if (pics.length) {
      showOther(`pics${JSON.stringify(pics.map(([k, l]) => [refKey(d.cards[k].file), l]))}`, () => h("div", { class: "g-guidepics" }, ...pics.map(([k, label]) => h("figure", null, h("img", { alt: d.cards[k].name, src: thumbUrl(d.cards[k].file, 640) }), h("figcaption", null, label)))));
      return;
    }
    showOther(`guide${mode}`, () => h("div", { class: "g-guide" }, icon(mode === "t2v" ? "text" : mode === "fl" ? "frames" : mode === "replace" ? "swap" : "grid", 30), h("b", null, t("gen.guide.title")),
      h("ol", null, ...[1, 2, 3].filter((n) => has(`gen.guide.${mode}.${n}`)).map((n) => h("li", null, t(`gen.guide.${mode}.${n}`))), h("li", null, t("gen.guide.go")))));
  }

  // ---- signals of the timeline ----
  if (!jobId && !quiet && GEN.includes(ws)) {
    const inResult = () => decide() === "result" && isRef(draft.get(ws).form.mode);
    offs.push(
      bus.on("seek", ({ t: at, a }) => {
        if (inResult() && player) { whole = true; part = ""; sync(); player?.pause(); player?.seek(Math.max(0, at - a)); return; }
        tab = "source";
        sync();
        player?.pause();
        player?.seek(at);
      }),
      bus.on("range", () => { if (inResult()) whole = true; sync(); }),
      bus.on("play", ({ a, b }) => {
        if (inResult() && player && readView() !== "single" && window.innerWidth >= 700) { whole = true; sync(); player?.play({ from: 0 }); return; }
        tab = "source";
        sync();
        player?.play({ from: a, to: b });
      }));
  }

  // ---- changes ----
  const later = debounce(sync, 30);
  let before = new Map();
  offs.push(draft.on(ws, later), store.on("settings", later), store.on("order", later), store.on("jobs", () => {
    // a job that has just ended: show it, unless the person looks at something else on purpose
    const map = new Map(jobs().map((r) => [r.id, r.state]));
    for (const r of jobs()) {
      const was = before.get(r.id);
      if (FINISHED.includes(r.state) || (jobId && (r.done_blocks || []).length)) merge([r]);
      if (was && ACTIVE.includes(was) && FINISHED.includes(r.state)) {
        if (tab === "live" || tab === "") { tab = ""; pick = ""; part = ""; whole = false; }
        reload();
      }
    }
    before = map;
    later();
  }), events.on("job_gone", (x) => { rows = rows.filter((r) => r.id !== x.id); later(); }), events.on("result", (x) => {
    if (details.has(x.id)) details.get(x.id).rev = -1;
    if (jobId === x.id) reload();
  }), events.onReset(reload));
  const timer = setInterval(() => { const r = active(); if (r && !document.hidden) showProgress(r); }, 1000);
  before = new Map(jobs().map((r) => [r.id, r.state]));
  merge(jobs());
  sync();
  loadRows();
  return {
    unmount() {
      dead = true;
      clearInterval(timer);
      later.cancel();
      reload.cancel();
      offs.forEach((f) => f?.());
      live.unmount();
      freeVideo(white);
      noPlayer();
      root.remove();
    },
  };
}
