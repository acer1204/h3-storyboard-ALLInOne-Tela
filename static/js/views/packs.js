// #/packs and #/packs/<id>: 製作包. Import, shot list, render shot by shot.
import { t } from "../core/i18n.js";
import { s2t } from "../core/s2t.js";
import { get, post, del, upload } from "../core/api.js";
import * as store from "../core/store.js";
import * as events from "../core/events.js";
import * as draft from "../core/draft.js";
import { go } from "../core/router.js";
import { toast, ask, busy } from "../core/ui.js";
import { fmtBytes, fmtDate } from "../core/dom.js";
import { mountStage } from "../gen/stage.js";
import { E, put, btn, badge, seg, select, input, scope, hint, errText, errorBox, spinner, empty, dropZone, pickFile, secs, ensureCss, findingList } from "../films/util.js";
import { icon } from "../films/icons.js";
import { mountMode, mountSettings, panel, reveal } from "../films/setup.js";
import { mountJoin, mountBar, mountJobLine } from "../films/run.js";
import { followJob, blockStates } from "../films/states.js";
import { ranges, parseRanges, RATIOS } from "../films/doc.js";

const WS = "pack";
const PAGE_WAIT = 20000;

export function mount(el, params = {}) {
  ensureCss();
  const root = E("div", { class: "fm-view" });
  el.append(root);
  let part = null, now = null;
  function show(p) {
    const id = (p && p.id) || "";
    if (id === now) return;
    now = id;
    if (part) part.unmount();
    put(root);
    part = id ? detail(root, id) : list(root);
  }
  show(params);
  return { unmount() { if (part) part.unmount(); el.replaceChildren(); }, update: show };
}

// ------------------------------------------------------------------ list

function list(el) {
  const s = scope();
  const box = E("div", { class: "fm-packs" }), sending = E("div");
  const zone = E("div", { class: "fm-drop slim", role: "group", "aria-label": t("films.packs.import") }, icon("box", 24), E("div", { class: "fm-grow" }, E("b", { text: t("films.packs.drop") }), E("span", { text: t("films.packs.drop_hint") })),
    btn(t("films.packs.choose"), async () => { const f = await pickFile(".zip"); if (f.length) send(f); }, { kind: "", ic: "upload" }));
  dropZone(zone, { onFiles: send });
  const folderBox = E("div");
  const listHead = E("h2", { class: "fm-h2", text: t("films.packs.list") });
  put(el, E("h1", { class: "vh", text: t("films.packs.title") }), E("p", { class: "vs", text: t("films.packs.sub") }), zone, sending, folderBox, listHead, box);

  function folder() {
    const about = store.get("about");
    if (!about || !about.local) { put(folderBox); return; }
    const path = input("", () => {}, { placeholder: t("films.packs.folder_ph"), "aria-label": t("films.packs.folder") });
    const add = btn(t("films.packs.folder_ok"), async () => {
      if (!path.value.trim()) { path.focus(); return; }
      try { const p = await busy(add, post("/api/packs/folder", { path: path.value.trim() }, { timeout: 60000 })); go("packs", { id: p.id }); } catch (e) { toast(errText(e), { kind: "error" }); }
    }, { kind: "ghost", ic: "folder" });
    path.addEventListener("keydown", (ev) => { if (ev.key === "Enter") add.click(); });
    put(folderBox, E("details", { class: "panel fm-fold" }, E("summary", { text: t("films.packs.folder") }), hint(t("films.packs.folder_hint")), E("div", { class: "row fm-gap" }, E("div", { class: "fm-grow" }, path), add)));
  }

  async function send(files) {
    const f = files[0];
    if (!/\.zip$/i.test(f.name)) return toast(t("films.packs.only_zip"), { kind: "error" });
    const stop = new AbortController();
    const bar = E("i"), text = E("span", { class: "hint", role: "status" });
    const row = E("div", { class: "panel fm-upload" }, E("div", { class: "row" }, E("b", { class: "fm-grow", text: f.name }), text, btn(t("films.cancel"), () => stop.abort(), { ic: "close" })), E("div", { class: "bar" }, bar));
    sending.append(row);
    try {
      const p = await upload(`/api/packs?name=${encodeURIComponent(f.name)}`, f, { signal: stop.signal, onProgress: (x) => { bar.style.width = `${Math.round(x * 100)}%`; text.textContent = x >= 1 ? t("films.packs.reading") : `${Math.round(x * 100)}% · ${fmtBytes(f.size)}`; } });
      row.remove();
      go("packs", { id: p.id });
    } catch (e) {
      row.remove();
      if (e.code !== "aborted") toast(errText(e), { kind: "error" });
    }
  }

  async function load() {
    if (!box.childElementCount) put(box, spinner());
    try {
      const { packs } = await get("/api/packs");
      const chosen = draft.get(WS).pack.id;
      listHead.hidden = !packs.length;
      put(box, packs.length ? packs.map((p) => E("article", { class: "fm-pack" + (p.id === chosen ? " on" : "") },
        E("button", { type: "button", class: "fm-packmain", on: { click: () => go("packs", { id: p.id }) } }, icon(p.kind === "folder" ? "folder" : "box", 26), E("span", { class: "fm-grow" }, E("b", { text: p.name }),
          E("small", { text: [p.needs_browser ? t("films.packs.unread") : t("films.packs.count", { n: p.count ?? 0 }), p.aspect_ratio, fmtDate(p.created)].filter(Boolean).join(" · ") }))),
        (p.errors || []).length ? badge(t("films.packs.errors_n", { n: p.errors.length }), "err") : null,
        btn("", () => remove(p, load), { ic: "trash", title: t("films.packs.remove"), cls: "fm-icon" }))) : empty("box", t("films.packs.none"), t("films.packs.none_text"), btn(t("films.packs.to_story"), () => go("story"), { kind: "ghost", ic: "book" }), btn(t("films.packs.to_rfilm"), () => go("rfilm"), { kind: "ghost", ic: "swap" })));
    } catch (e) { put(box, errorBox(e, load)); }
  }
  s.add(events.on("pack", load));
  s.add(events.onReset(load));
  s.add(store.on("about", folder));
  folder(); load();
  return { unmount() { s.end(); } };
}

async function remove(p, done) {
  const a = await ask({ title: t("films.packs.remove_q", { name: p.name }), body: t(p.kind === "folder" ? "films.packs.remove_folder" : "films.packs.remove_zip"), buttons: [{ id: "cancel", label: t("films.cancel"), kind: "ghost" }, { id: "yes", label: t("films.packs.remove"), kind: "danger" }] });
  if (!a) return;
  try {
    await del(`/api/packs/${p.id}`);
    if (draft.get(WS).pack.id === p.id) draft.edit(WS, (set) => { set("pack.id", ""); set("pack.transitions", {}); set("film.picks", null); }, "films");
    done();
  } catch (e) { toast(errText(e), { kind: "error" }); }
}

// ------------------------------------------------------------------ one pack

/** Shots of a page that builds its cards with script: rendered in a frame without any rights, answer by postMessage. */
function readPage(id, host, signal) {
  return new Promise((ok, no) => {
    const frame = E("iframe", { class: "fm-reader", sandbox: "allow-scripts", src: `/api/packs/${encodeURIComponent(id)}/page`, title: t("films.packs.reading"), tabindex: -1, "aria-hidden": "true" });
    const end = (fn, v) => { clearTimeout(timer); window.removeEventListener("message", take); frame.remove(); fn(v); };
    const timer = setTimeout(() => end(no, new Error(t("films.packs.read_slow"))), PAGE_WAIT);
    function take(ev) {
      if (ev.source !== frame.contentWindow) return;
      const d = ev.data;
      if (!d || d.type !== "h3tela-pack") return;
      if (!Array.isArray(d.shots) || !d.shots.length) return end(no, new Error(t("films.packs.read_none")));
      end(ok, { shots: d.shots.slice(0, 1000), aspect_ratio: String(d.aspect_ratio || "") });
    }
    window.addEventListener("message", take);
    signal.addEventListener("abort", () => end(no, new DOMException("aborted", "AbortError")), { once: true });
    host.append(frame);
  });
}

function detail(el, id) {
  const s = scope(), stop = new AbortController();
  s.add(() => stop.abort());
  let pack = null, inner = null, reading = false, shown = "";
  const title = E("h1", { class: "vh", text: t("films.packs.title") }), sub = E("p", { class: "vs" });
  const body = E("div"), hidden = E("div", { class: "fm-hidden" });
  put(el, E("div", { class: "fm-backrow" }, btn(t("films.packs.back"), () => go("packs"), { ic: "back" })), title, sub, body, hidden);
  put(body, spinner());

  /** `changed`: after a "pack" event, which also comes without other shots; then the page stays as it is. */
  async function load(changed = false) {
    let now;
    try { now = await get(`/api/packs/${encodeURIComponent(id)}`); }
    catch (e) { if (changed) return; if (inner) { inner.end(); inner = null; } put(body, errorBox(e, e.code === "not_found" ? null : () => load())); return; }
    if (stop.signal.aborted || (changed && (reading || JSON.stringify(now.shots) === shown))) return;
    pack = now;
    shown = JSON.stringify(pack.shots);
    title.textContent = pack.name;
    sub.textContent = pack.needs_browser && !pack.shots.length ? t("films.packs.unread") : t("films.packs.meta", { n: pack.shots.length, len: secs(pack.shots.reduce((a, x) => a + (Number(x.seconds) || 0), 0)), ratio: pack.aspect_ratio || "—" });
    if (pack.needs_browser && !pack.shots.length) read();
    else open();
  }
  async function read() {
    if (reading) return;
    reading = true;
    put(body, spinner(t("films.packs.reading")), hint(t("films.packs.reading_hint")));
    try {
      const found = await readPage(id, hidden, stop.signal);
      pack = await post(`/api/packs/${encodeURIComponent(id)}/shots`, found, { timeout: 60000 });
      load();
    } catch (e) { if (e.name !== "AbortError") put(body, errorBox(e, read), hint(t("films.packs.read_help"))); } finally { reading = false; }
  }
  function open() {
    const d = draft.get(WS);
    if (d.pack.id !== id) {
      draft.edit(WS, (set) => {
        set("pack.id", id); set("pack.transitions", {}); set("film.picks", null); set("title", pack.name);
        if (RATIOS.includes(pack.aspect_ratio)) set("form.ratio", pack.aspect_ratio);
        set("pack.lang", pack.shots.some((x) => x.prompt_zh) || !pack.shots.some((x) => x.prompt_en) ? "zh" : "en");
      }, "films");
    }
    if (inner) inner.end();
    inner = scope();
    shots(body, pack, inner, (p) => { pack = p; });
  }
  s.add(() => inner && inner.end());
  s.add(events.on("pack", (d) => { if (d.id !== id) return; if (d.gone) go("packs"); else load(true); }));
  load();
  return { unmount() { s.end(); } };
}

function shots(el, pack, s, keep) {
  const d = () => draft.get(WS), all = pack.shots.map((_, i) => i + 1);
  const picks = () => d().film.picks || all;
  let job = null, last = 0, errors = pack.errors || [];
  const setPicks = (list) => draft.patch(WS, "film.picks", all.every((n) => list.includes(n)) ? null : [...new Set(list)].sort((a, b) => a - b), "films");

  const jobline = E("div", { hidden: true }), stageBox = E("div", { class: "fm-stage", hidden: true });
  const count = E("span", { class: "fm-count", role: "status" }), box = E("ol", { class: "fm-shots" });
  const range = input("", () => {}, { class: "inp fm-range", placeholder: t("films.blocks.range_ph"), "aria-label": t("films.blocks.range") });
  range.addEventListener("change", () => { const l = parseRanges(range.value, all.length); range.classList.toggle("bad", l === null); if (l) setPicks(range.value.trim() ? l : all); });
  const langs = [["zh", t("films.packs.zh")], ["en", t("films.packs.en")]].filter(([k]) => pack.shots.some((x) => x[`prompt_${k}`]));
  const lang = seg(langs.length ? langs : [["zh", t("films.packs.zh")]], d().pack.lang, (v) => { draft.patch(WS, "pack.lang", v, "films"); draw(); }, { label: t("films.packs.lang") });
  const joins = select([["", t("films.packs.join_all")], ["own", t("films.packs.join_pack")], ["硬切", t("films.ed.join_cut")], ["接续", t("films.ed.join_cont")]], "", (v) => { if (!v) return; draft.patch(WS, "pack.transitions", v === "own" ? {} : Object.fromEntries(pack.shots.map((x) => [x.id, v])), "films"); joins.value = ""; draw(); }, { "aria-label": t("films.packs.join_all") });
  const result = E("div", { "aria-live": "polite" });
  const test = btn(t("films.packs.check"), async () => {
    try {
      const p = await busy(test, post(`/api/packs/${pack.id}/prepare`, { lang: d().pack.lang, transitions: d().pack.transitions }));
      keep(p); errors = p.errors || [];
      put(result, errors.length ? E("p", { class: "fm-bad", text: t("films.packs.check_bad", { n: errors.length }) }) : E("p", { class: "fm-ok", text: t("films.packs.check_ok", { n: p.shots.length }) }));
    } catch (e) {
      const l = e.details && (e.details.errors || (e.details.pack && e.details.pack.errors));
      if (Array.isArray(l)) errors = l;
      put(result, errorBox(e));
    }
    draw();
  }, { ic: "check", title: t("films.packs.check_why") });

  const rows = pack.shots.map((x, i) => shotRow(x, i + 1));
  put(box, rows.map((r) => r.el));
  const modeBox = E("div"), joinBox = E("div"), setBox = E("div", { class: "fm-pset" }), bar = E("div", { class: "fm-topbar" });
  const ratio = pack.aspect_ratio && !RATIOS.includes(pack.aspect_ratio) ? E("p", { class: "fm-warn", text: t("films.packs.ratio", { r: pack.aspect_ratio }) }) : null;
  put(el, bar, jobline, stageBox, E("div", { class: "fm-film" },
    E("section", { class: "panel" }, E("div", { class: "row fm-lhead", "data-field": "film.picks" }, count, E("span", { class: "fsep" }), btn(t("films.blocks.all"), () => setPicks(all)), btn(t("films.blocks.invert"), () => setPicks(all.filter((n) => !picks().includes(n)))), range),
      E("div", { class: "row fm-packtools", "data-field": "pack.transitions" }, langs.length > 1 ? lang.el : null, joins, test), result, unnamed(errors, pack), box),
    E("section", { class: "panel g-halves" }, E("div", null, modeBox, ratio, hint(t("films.packs.mode_hint"))), joinBox), setBox));
  s.add(mountMode(modeBox, { ws: WS }));
  s.add(mountJoin(joinBox, { ws: WS }));
  s.add(mountSettings(setBox, { ws: WS, groups: ["common", "sampling", "output", "advanced"], fold: false }));
  s.add(mountBar(bar, { ws: WS, title: () => d().title || pack.name, reason: () => (!pack.shots.length ? t("films.packs.no_shots") : d().film.picks && !d().film.picks.length ? t("films.why.none_shot") : "") }));
  const line = s.add(mountJobLine(jobline, { ws: WS }));
  let stage = null, staged = "";
  const follow = followJob("pack", (row) => {
    job = row; line.set(row);
    const id = row ? row.id : "";
    if (id !== staged) {
      staged = id;
      if (stage) stage.unmount();
      stage = null; stageBox.hidden = !id; put(stageBox);
      if (id) stage = mountStage(stageBox, { ws: WS, jobId: id });
    }
    draw();
  });
  s.add(() => { follow.end(); if (stage) stage.unmount(); });
  follow.key(pack.id);
  s.add(draft.on(WS, draw));
  s.listen(window, "h3:focus", (ev) => { const x = ev.detail || {}; if (x.ws === WS) { reveal(el, x.field); if (x.block && rows[x.block - 1]) { rows[x.block - 1].open(); rows[x.block - 1].el.scrollIntoView({ block: "center" }); } } });
  draw();

  function draw() {
    const on = new Set(picks()), st = blockStates(job);
    count.textContent = t("films.packs.picked", { n: all.length, picked: on.size, len: secs(pack.shots.reduce((a, x, i) => a + (on.has(i + 1) ? Number(x.seconds) || 0 : 0), 0)) });
    if (document.activeElement !== range) range.value = on.size === all.length ? "" : ranges(on);
    lang.set(d().pack.lang);
    rows.forEach((r) => r.update(on, st));
  }

  function shotRow(x, n) {
    const box_ = E("input", { type: "checkbox", "aria-label": t("films.packs.tick", { n }) });
    box_.addEventListener("click", (ev) => {
      const lo = Math.min(n, last || n), hi = Math.max(n, last || n), span = ev.shiftKey && last ? all.filter((k) => k >= lo && k <= hi) : [n];
      last = n;
      setPicks(box_.checked ? picks().concat(span) : picks().filter((k) => !span.includes(k)));
    });
    const state = E("span", { class: "fm-state" }), bad = E("div"), text = E("p", { class: "fm-text" }), join = select([["", ""], ["硬切", t("films.ed.join_cut")], ["接续", t("films.ed.join_cont")]], "", (v) => {
      const next = { ...d().pack.transitions };
      if (v) next[x.id] = v; else delete next[x.id];
      draft.patch(WS, "pack.transitions", next, "films");
    }, { "aria-label": t("films.packs.join_shot", { n }) });
    const cut = /^(硬切|切|切镜|剪切|cut|hardcut|hard_cut|hard cut)$/i.test(x.transition || "") || !x.transition;
    join.options[0].textContent = t("films.packs.join_from", { v: t(cut ? "films.ed.join_cut" : "films.ed.join_cont") });
    if (n === 1) join.hidden = true;                       // nothing comes before it
    const media = (x.media || []).map((m) => (m.kind === "audio" ? E("span", { class: "chip", text: m.file.split("/").pop() }) : cover(m)));
    const full = E("details", { class: "fm-more" }, E("summary", { text: t("films.packs.prompt") }));
    full.addEventListener("toggle", () => { if (full.open && !full._full) { full._full = E("pre", { class: "fm-pre" }); full.append(full._full); } fill(); });
    const fill = () => { if (full._full) full._full.textContent = x[`prompt_${d().pack.lang}`] || t("films.packs.no_lang"); };
    const li = E("li", { class: "fm-block fm-shotrow", data: { n } }, E("label", { class: "fm-no" }, box_, E("b", { text: String(n).padStart(2, "0") })),
      E("div", { class: "fm-grow" }, E("div", { class: "fm-bhead" }, E("b", { class: "fm-shottitle", text: s2t(x.title || x.id) }), E("span", { class: "fm-len", text: `${x.id} · ${secs(x.seconds)}${x.range ? ` · ${x.range}` : ""}` }), state), media.length ? E("div", { class: "fm-media" }, media) : null, text, bad, full),
      E("div", { class: "fm-joinsel" }, join));
    return {
      el: li, open() { full.open = true; },
      update(on, st) {
        box_.checked = on.has(n); li.classList.toggle("off", !on.has(n));
        const v = d().pack.transitions[x.id] || "";
        if (document.activeElement !== join) join.value = v;
        const p = x[`prompt_${d().pack.lang}`] || "", short = p.slice(0, 220) || t("films.packs.no_lang");
        if (text.textContent !== short) { text.textContent = short; fill(); }
        text.classList.toggle("fm-bad", !p);
        const f = st.get(n), sig = JSON.stringify([f, errors]);
        if (li._sig === sig) return;
        li._sig = sig;
        put(state, f ? badge(f.text + (f.state === "run" && f.part ? ` ${Math.round(f.part * 100)}%` : ""), f.tone, f.detail) : null);
        put(bad, findingList([...errors.filter((e) => e.id === x.id).map((e) => ({ text: s2t(e.text), level: "error" })), ...(f && f.state === "error" && f.detail ? [{ text: f.detail, level: "error" }] : [])]));
      },
    };
  }
  function cover(m) {
    const src = `/api/packs/${encodeURIComponent(pack.id)}/media?file=${encodeURIComponent(m.file)}`;
    const img = E("img", { src: src + "&w=320", alt: m.file.split("/").pop(), loading: "lazy", on: { error: () => { img.replaceWith(icon(m.kind === "video" ? "film" : "image", 22)); } } });
    return E("a", { class: "fm-thumb", href: src, target: "_blank", rel: "noopener", title: m.file.split("/").pop() }, img);
  }
}

/** Errors that belong to no shot. */
function unnamed(errors, pack) {
  return findingList(errors.filter((e) => !pack.shots.some((x) => x.id === e.id)).map((e) => ({ text: (e.id ? e.id + "：" : "") + s2t(e.text), level: "error" })));
}
