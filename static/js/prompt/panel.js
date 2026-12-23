// The complete prompt area of the generate view: editor, tags, templates, windows, auto-fill, negative, AI.
import { h, clear, keyed, fmtDur, debounce } from "../core/dom.js";
import { t } from "../core/i18n.js";
import { s2t } from "../core/s2t.js";
import { get, post, thumbUrl, fileUrl } from "../core/api.js";
import * as store from "../core/store.js";
import * as draftOf from "../core/draft.js";
import * as check from "../core/check.js";
import { go } from "../core/router.js";
import { menu, toast, ask, sheet, longPress, busy } from "../core/ui.js";
import { icon } from "../core/icons.js";
import { tagOf, fixAliases, tokens, splitParts, tradCount, hasSections, SECTIONS, hanCount, isEnglish } from "./syntax.js";
import { LANGS } from "./vocab.js";
import { btn, lock, sw, seg, note, isFrame, errText, withOwnSound } from "./bits.js";
import { cardThumb, kindLabel, sortKeys } from "./editor.js";
import { mountBody, windowsOf } from "./windows.js";
import { openTemplates } from "./templates.js";
import { openFill } from "./fill.js";
import { openLooks, writeLooks, hasLook } from "./looks.js";
import { mountAI, startWriting, unusedText, newText, oldText, decide } from "./ai.js";
import { findings, copyText } from "./job.js";

const GEN = ["multi", "replace", "fl", "t2v"];
const MINE = /^(form\.(prompt|neg|auto_fill|looks)|ai\b)/;
const LANG_KEY = "h3tela.promptLang";

// ---- actions of the checks (8.2) that belong to this module ----
async function rewrite(ws) {
  const id = await startWriting(ws);
  if (id) window.dispatchEvent(new CustomEvent("h3:focus", { detail: { ws, field: "ai", block: null } }));
  return !!id;
}
const ready = import("../gen/submit.js").then((m) => {
  // false: the sending ends here, the new text has to be written first
  m.registerAction("llm_parts", async (ws) => { await rewrite(ws); return false; });
  m.registerAction("rewrite", async (ws) => { await rewrite(ws); return false; });
  m.registerQuestion(unusedText);
  m.registerAction("new_text", newText);
  m.registerAction("old_text", oldText);
  m.registerAction("text_decided", decide);
  m.registerAction("write_looks", (ws) => writeLooks(ws));
}).catch((e) => console.warn("prompt: actions not registered", e));
export { ready };

/** Large preview of a card next to its tag. Takes no focus and never blocks the pointer. */
function peek(anchor, key, card) {
  let video = null, body;
  if (key.startsWith("image")) body = h("img", { src: thumbUrl(card.file, 640), alt: "" });
  else if (key.startsWith("video")) {
    const [a, b] = card.trim || [0, 0];
    video = h("video", { src: fileUrl(card.file), muted: true, playsInline: true, autoplay: true, preload: "metadata", poster: thumbUrl(card.file, 320) });
    video.addEventListener("loadedmetadata", () => { if (a) video.currentTime = a; });
    video.addEventListener("timeupdate", () => { if (b && video.currentTime >= b) video.currentTime = a; });
    video.addEventListener("ended", () => { video.currentTime = a; video.play().catch(() => {}); });
    body = video;
  }
  const el = h("div", { class: "pr-peek" }, body, h("b", null, `${kindLabel(key)}  ${tagOf(key)}`), h("span", null, card.name || ""),
    card.info?.duration ? h("span", null, fmtDur(card.info.duration)) : null, card.desc ? h("span", null, card.desc) : null);
  document.body.append(el);
  const r = anchor.getBoundingClientRect(), w = el.offsetWidth, hh = Math.max(el.offsetHeight, body ? 220 : 0);
  el.style.left = `${Math.max(8, Math.min(r.left, document.documentElement.clientWidth - w - 8))}px`;
  if (r.top > hh + 12) el.style.bottom = `${window.innerHeight - r.top + 8}px`; else el.style.top = `${r.bottom + 8}px`;
  return () => {
    if (video) { video.pause(); video.removeAttribute("src"); video.load(); }
    el.remove();
  };
}

export function mountPrompt(el, { ws }) {
  if (!GEN.includes(ws)) {
    // md and packs carry their own prompts; nothing typed here would be used.
    const box = h("section", { class: "panel" }, h("h3", null, t("prompt.title")),
      h("p", { class: "ph" }, t(ws === "pack" ? "prompt.lockedPack" : "prompt.lockedMd")),
      btn(t(ws === "pack" ? "prompt.toPacks" : "prompt.toMd"), () => go(ws === "pack" ? "packs" : ws)));
    el.append(box);
    return { unmount: () => box.remove() };
  }

  const d = () => draftOf.get(ws), offs = [];
  const prompt = () => d().form.prompt || "";
  const setPrompt = (text) => draftOf.patch(ws, "form.prompt", text, "prompt");
  let dead = false, want = "", zh = false, shutPeek = null;

  /** Cards for the editor; null in 首尾幀 and 文生影片, where a tag means nothing. */
  function cards() {
    if (isFrame(d())) return null;
    const off = new Map((check.get(ws)?.cards?.unsent || []).map((x) => [x.card, x.reason]));
    const map = new Map(sortKeys(Object.keys(d().cards)).map((k) => [k, off.has(k) ? { ...d().cards[k], unsent: off.get(k) || " " } : d().cards[k]]));
    const eff = check.get(ws)?.effective;
    return eff?.remake ? map : withOwnSound(map, eff?.audio || d().form.audio);
  }

  // ---- head ----
  const count = h("span", { class: "hint pr-num" });
  let speech = "Chinese";
  try { speech = LANGS.find((x) => x === localStorage.getItem(LANG_KEY)) || speech; } catch { /* closed */ }
  const say = btn(t("prompt.say"), () => body.editor().wrap(`<d>[${speech}] `, "</d>"), { ic: "volume" });
  say.addEventListener("pointerdown", (e) => e.preventDefault());       // keep the selection of the text
  const sayMore = h("button", { type: "button", class: "btn ghost mini pr-caret", "aria-haspopup": "menu", "aria-label": t("prompt.sayLang"), title: t("prompt.sayLang"), onclick: () => menu(sayMore, LANGS.map((x) => ({
    id: x, label: t(`prompt.lang.${x}`), icon: x === speech ? "check" : "", on: x === speech,
    run: () => { speech = x; try { localStorage.setItem(LANG_KEY, x); } catch { /* closed */ } sayTitle(); },
  }))) }, icon("down", 13));
  const sayTitle = () => { say.title = t("prompt.sayTitle", { lang: t(`prompt.lang.${speech}`) }); };
  sayTitle();
  const tpl = btn(t("prompt.templates"), () => openTemplates(tpl, { mode: d().form.mode, current: prompt, use: setWhole }), { ic: "file" });
  const test = btn(t("prompt.check"), () => busy(test, runCheck()), { ic: "check", title: t("prompt.checkTitle") });
  const zhB = btn(t("prompt.zh.title"), () => { zh = !zh; drawZh(); }, { ic: "eye", title: t("prompt.zh.hint") });
  zhB.setAttribute("aria-pressed", "false");
  const more = h("button", { type: "button", class: "btn ghost mini", "aria-haspopup": "menu", "aria-label": t("prompt.more"), title: t("prompt.more"), onclick: openMore }, icon("more", 15));

  function openMore() {
    const none = !prompt().trim(), why = none ? t("prompt.tpl.emptyBox") : "";
    menu(more, [
      { id: "copy", label: t("prompt.copy"), icon: "copy", disabled: none, why, run: () => copyText(prompt()) },
      { id: "hans", label: t("prompt.toHans"), icon: "swap", disabled: none, why, run: toHans },
      { id: "tags", label: t("prompt.toTags"), icon: "tag", disabled: isFrame(d()) || !fixAliases(prompt()).count, why: t("prompt.noAliases"), run: toTags },
      { id: "looks", label: t("prompt.looks.menu"), icon: "person", disabled: !Object.values(d().form.looks || {}).some(hasLook), why: t("prompt.looks.none"), run: () => writeLooks(ws) },
      null,
      { id: "wipe", label: t("prompt.wipe"), icon: "trash", danger: true, disabled: none, why, run: () => setWhole("") },
    ]);
  }

  // ---- parts of the panel ----
  const stale = h("div", { class: "pr-stale" });
  const heads = h("p", { class: "hint pr-heads", hidden: true });          // the fixed English headings, explained while they are there
  const tags = h("div", { class: "pr-tags", role: "group", "aria-label": t("prompt.tags") });
  const tagHint = h("p", { class: "hint" });
  const parts = h("div", { class: "pr-win" });
  const bodyHost = h("div");
  const zhPane = h("div", { class: "pr-zh", hidden: true });
  const result = h("div", { "aria-live": "polite" });
  const issues = h("div", { class: "pr-issues", "aria-live": "polite" });
  const body = mountBody(bodyHost, { get: prompt, set: (x) => { setPrompt(x); clear(result); }, cards, label: t("prompt.title"), placeholder: "", onView: () => layout() });

  const fillSw = sw(true, t("prompt.fill.auto"), (v) => draftOf.patch(ws, "form.auto_fill", v, "prompt"), "form.auto_fill");
  const fillState = h("span", { class: "hint" });
  const fillLang = seg([["zh", t("prompt.ai.lang.zh")], ["en", t("prompt.ai.lang.en")]], "zh", (v) => draftOf.patch(ws, "form.fill_lang", v, "prompt"), t("prompt.fill.lang"));
  fillLang.el.dataset.field = "form.fill_lang";
  const fillB = btn(t("prompt.fill.title"), () => openFill(ws), { ic: "eye" });
  const fillRow = h("div", { class: "pr-row" }, fillSw.el, fillState, h("span", { class: "pr-grow" }), h("span", { class: "row" }, fillLang.el, fillB));

  const neg = h("textarea", { class: "area pr-neg-t", rows: 2, "aria-label": t("prompt.neg"), placeholder: t("prompt.negPh") });
  neg.addEventListener("input", () => { draftOf.patch(ws, "form.neg", neg.value, "prompt"); drawNeg(); });
  const negState = h("span", { class: "hint" });
  const negBox = h("details", { class: "pr-neg", "data-field": "form.neg" }, h("summary", null, h("span", null, t("prompt.neg")), negState), neg);
  negBox.open = !!d().form.neg;

  const panel = h("section", { class: "panel pr-panel" },
    h("div", { class: "pr-head" }, h("h3", null, t("prompt.step2")), count, h("span", { class: "pr-grow" }),
      h("div", { class: "row pr-tools" }, tpl, h("span", { class: "pr-pair" }, say, sayMore), test, zhB, more)),
    h("p", { class: "hint pr-what" }, t("prompt.what")), stale, tags, tagHint, parts, heads, bodyHost, zhPane, issues, result, fillRow, negBox);
  const ai = mountAI(el, { ws });
  el.append(panel);

  // ---- whole text ----
  function setWhole(text) {
    const old = prompt();
    if (text === old) return;
    clear(result);
    if (body.view() === "raw") { body.editor().replace(text); return; }          // the browser's undo works here
    setPrompt(text);
    body.sync(true);
    toast(t("prompt.replaced"), { action: { label: t("prompt.undo"), run: () => { setPrompt(old); body.sync(true); } } });
  }
  function toTags() {
    const fixed = fixAliases(prompt());
    if (!fixed.count) return;
    setWhole(fixed.text);
    toast(t("prompt.tagsFixed", { n: fixed.count }), { kind: "ok" });
  }
  async function toHans() {
    try {
      const old = prompt(), got = await post("/api/prompt/hans", { text: old });
      if (!got.changed || got.text === old) { toast(t("prompt.hansSame"), { kind: "info" }); return; }
      const ok = await ask({ title: t("prompt.toHans"), body: h("div", null, h("p", { class: "ph" }, t("prompt.hansHint")), h("pre", { class: "pr-pre" }, got.text)),
        buttons: [{ id: "cancel", label: t("prompt.cancel"), kind: "ghost" }, { id: "ok", label: t("prompt.hansGo"), kind: "primary" }] });
      if (ok?.id === "ok") setWhole(got.text);
    } catch (e) { toast(errText(e), { kind: "error" }); }
  }

  async function runCheck() {
    clear(result);
    try {
      await draftOf.flush(ws);
      const sent = prompt(), got = await post("/api/prompt/check", { draft: d() });
      if (dead) return;
      const total = got.parts.reduce((n, p) => n + p.errors.length + p.warnings.length, 0);
      if (!total) result.append(note("ok", t("prompt.checkOk")));
      got.parts.forEach((p, i) => {
        if (!p.errors.length && !p.warnings.length && !p.fixed?.length) return;
        const list = h("ul", { class: "pr-find" });
        findings(list, p, (n) => body.line(i, n));
        result.append(h("div", null, got.parts.length > 1 ? h("b", null, t("prompt.unit.part", { n: i + 1 })) : null, list));
      });
      if (got.text && got.text !== sent) {
        result.append(note("info", h("span", null, t("prompt.fixable")), btn(t("prompt.fix"), () => { if (prompt() === sent) setWhole(got.text); else runCheck(); }, { ic: "magic" })));
      }
      for (const x of got.stale || []) result.append(note("warn", x));
    } catch (e) { result.append(note("err", errText(e))); }
  }

  async function splitShots() {
    const wins = windowsOf(check.get(ws));
    try {
      const got = await post("/api/prompt/split_shots", { text: prompt(), windows: wins });
      setWhole(got.text);
      want = "";
      layout();
      clear(result);
      for (const w of got.warnings || []) result.append(note("warn", w));
      toast(t("prompt.win.splitDone", { n: got.parts }), { kind: "ok" });
    } catch (e) { toast(errText(e), { kind: "error" }); }
  }
  async function brief() {
    try {
      const { text } = await post("/api/prompt/brief", { draft: d() });
      sheet({ title: t("prompt.win.brief"), wide: true, body: h("div", null, h("p", { class: "ph" }, t("prompt.win.briefHint")), h("pre", { class: "pr-pre" }, text), h("div", { class: "row pr-foot" }, btn(t("prompt.copy"), () => copyText(text), { ic: "copy", kind: "primary" }))) });
    } catch (e) { toast(errText(e), { kind: "error" }); }
  }

  // ---- drawing ----
  function drawTags() {
    const map = cards();
    tags.hidden = !map || !map.size;
    tagHint.textContent = !map ? "" : t(map.size ? "prompt.tag.how" : "prompt.tag.none");
    tagHint.hidden = !tagHint.textContent;
    if (!map) return;
    keyed(tags, [...map.keys()], (k) => k, makeTag, (node, key) => node._draw(map.get(key)));
  }
  function makeTag(key) {
    let card = null, timer = 0;
    const thumb = h("span"), text = h("span"), n = Number(key.split(":")[1]);
    const main = h("button", { type: "button", class: "pr-tag-b" }, thumb, text);
    main.addEventListener("pointerdown", (e) => { if (e.pointerType === "mouse") e.preventDefault(); });
    main.addEventListener("click", () => {
      if (card.unsent) toast(t("prompt.tag.unsent", { why: card.unsent }), { kind: "warn" });
      else body.editor().insert(tagOf(key));
    });
    const hide = () => { clearTimeout(timer); shutPeek?.(); shutPeek = null; };
    const open = () => { hide(); shutPeek = peek(main, key, card); };
    main.addEventListener("pointerenter", (e) => { if (e.pointerType === "mouse") { clearTimeout(timer); timer = setTimeout(open, 350); } });
    main.addEventListener("pointerleave", hide);
    main.addEventListener("blur", hide);
    longPress(main, () => { open(); document.addEventListener("pointerdown", hide, { once: true }); });
    const look = key.startsWith("image") ? h("button", { type: "button", class: "pr-tag-l", onclick: () => openLooks(ws, n) }) : null;
    const node = h("span", { class: "pr-tag" }, main, look);
    let file = "";
    node._draw = (c) => {
      card = c;
      const now = JSON.stringify(c.file);
      if (now !== file) { file = now; thumb.replaceChildren(cardThumb(key, c)); }
      text.textContent = kindLabel(key);
      node.classList.toggle("pr-off", !!c.unsent);
      main.setAttribute("aria-label", t("prompt.tag.insert", { tag: tagOf(key) }));
      main.title = c.unsent ? t("prompt.tag.unsent", { why: c.unsent }) : t("prompt.tag.insert", { tag: tagOf(key) }) + (key === "audio:1" && c.desc ? `\n${c.desc}` : "");
      if (look) {
        const full = hasLook(d().form.looks?.[n]);
        look.replaceChildren(icon(full ? "check" : "person", 14), h("span", null, t("prompt.looks.short")));
        look.classList.toggle("on", full);
        look.title = t("prompt.looks.title", { n });
        look.setAttribute("aria-label", look.title);
      }
    };
    return node;
  }

  /** Which view fits: parts when there are several or the check asks for them; never while typing. */
  function layout() {
    if (dead) return;
    const pf = check.get(ws), wins = windowsOf(pf), n = splitParts(prompt()).length;
    const asked = (pf?.issues || []).some((i) => i.code === "window_parts");
    const auto = n > 1 || asked ? "parts" : "raw";
    const next = wins.length > 1 || n > 1 ? want || auto : "raw";
    if (body.view() && next !== body.view() && body.busy()) return;
    body.show(next, wins);
    drawWindows(wins, n, asked);
  }
  let winSig = "";
  function drawWindows(wins, n, asked) {
    const on = wins.length > 1 || n > 1, view = body.view(), text = prompt();
    const shots = tokens(text).some((x) => x.type === "shot");
    const sig = JSON.stringify([on, wins, n, view, asked, shots, d().form.mode]);
    if (sig === winSig) return;
    winSig = sig;
    clear(parts);
    parts.hidden = !on;
    if (!on) return;
    const swap = seg([["parts", t("prompt.win.parts")], ["raw", t("prompt.win.raw")]], view, (v) => { want = v; document.activeElement?.blur(); layout(); }, t("prompt.win.view"));
    const split = btn(t("prompt.win.split"), () => busy(split, splitShots()), { ic: "cut" });
    lock(split, wins.length < 2 ? t("prompt.win.off") : shots ? "" : t("prompt.win.noShots"));
    const llm = btn(t("prompt.win.llm"), () => busy(llm, rewrite(ws)), { ic: "magic" });
    const copy = btn(t("prompt.win.brief"), () => busy(copy, brief()), { ic: "copy" });
    parts.append(h("div", { class: "row" }, swap.el, h("span", { class: "hint" }, wins.length ? t("prompt.win.count", { w: wins.length, p: n }) : t("prompt.win.partsOnly", { p: n })), h("span", { class: "pr-grow" }), split, llm, copy));
    if (wins.length > 1 && n === 1 && !asked && !isFrame(d()) && d().cards["video:1"]) parts.append(h("p", { class: "hint" }, t("prompt.win.oneIsFine")));
  }

  const ACTIONS = {
    rewrite: () => rewrite(ws), llm_parts: () => rewrite(ws), split_shots: splitShots, write_looks: () => writeLooks(ws),
    keep_prompt: () => {
      const { stamp } = d(), now = (check.get(ws)?.issues || []).find((i) => i.code === "prompt_stale")?.details?.stamp;
      if (stamp?.job) decide(stamp.job);
      draftOf.patch(ws, "stamp", stamp && now && Object.keys(now).length ? { ...stamp, ...now } : null, "prompt");
    },
  };
  let issueSig = "";
  function drawIssues() {
    const names = hasSections(prompt()) ? SECTIONS.filter((x) => new RegExp(`^[ \\t]*${x}\\s*[:：]`, "im").test(prompt())) : [];
    const about = names.length ? `${t("prompt.heads")} ${names.map((x) => `${x} = ${t(`prompt.head.${x}`)}`).join("、")}` : "";
    if (heads.textContent !== about) heads.textContent = about;
    heads.hidden = !about;
    const pf = check.get(ws), all = pf?.issues || [];
    const list = all.filter((i) => MINE.test(i.field || "") && !["prompt_empty", "prompt_stale", "wish_changed", "cards_changed"].includes(i.code));
    const old = all.find((i) => i.code === "prompt_stale");
    const alias = isFrame(d()) ? 0 : fixAliases(prompt()).count, trad = tradCount(prompt().replace(/<d>[\s\S]*?<\/d>/g, ""));
    const sig = JSON.stringify([list, old, alias, trad >= 3]);
    if (sig === issueSig) return;
    issueSig = sig;
    clear(issues);
    clear(stale);
    if (old) stale.append(note("warn", h("span", null, old.text || t("prompt.stale")), btn(t("prompt.ai.again"), (e, b) => busy(b, rewrite(ws)), { ic: "refresh" }), btn(t("prompt.keep"), ACTIONS.keep_prompt)));
    if (alias) issues.append(note("warn", h("span", null, t("prompt.aliasNote", { n: alias })), btn(t("prompt.toTags"), toTags, { ic: "tag" })));
    if (trad >= 3) issues.append(note("info", h("span", null, t("prompt.tradNote")), btn(t("prompt.toHans"), toHans, { ic: "swap" })));
    for (const i of list) {
      const acts = (i.actions || []).filter((a) => ACTIONS[a.id]).map((a) => btn(a.label, (e, b) => busy(b, Promise.resolve(ACTIONS[a.id]()))));
      issues.append(note(i.level === "block" ? "err" : "warn", h("span", null, i.text), ...acts));
    }
  }

  function drawFill() {
    const draft = d(), frame = isFrame(draft), pf = check.get(ws), e = pf?.effective;
    fillRow.hidden = frame;
    if (frame) return;
    const why = (e?.locked || []).includes("form.auto_fill") ? e.autofill_reason || t("prompt.v.none") : "";
    fillSw.set(draft.form.auto_fill, why);
    fillLang.el.hidden = draft.form.mode !== "replace" || !draft.form.auto_fill;
    fillLang.set(draft.form.fill_lang, draft.form.auto_fill && !why ? "" : t("prompt.fill.offWhy"));
    fillLang.el.title ||= t("prompt.fill.langHint");
    fillState.textContent = !e ? t("prompt.fill.wait") : e.autofill ? t("prompt.fill.will") : t("prompt.fill.wont", { why: e.autofill_reason || t("prompt.fill.offWhy") });
    lock(fillB, prompt().trim() ? "" : t("prompt.tpl.emptyBox"));
  }

  function drawNeg() {
    const f = d().form, pf = check.get(ws), e = pf?.effective;
    if (document.activeElement !== neg && neg.value !== f.neg) neg.value = f.neg;
    negState.textContent = !e || e.neg ? "" : t("prompt.negOff", { why: t(pf.numbers?.windowed ? "prompt.negWindows" : Number(e.cfg) > 1 ? "prompt.negEmpty" : "prompt.negCfg") });
    negState.classList.toggle("pr-warn-t", !!f.neg && !!negState.textContent);
  }

  let zhOf = "";
  async function drawZh() {
    zhB.setAttribute("aria-pressed", String(zh));
    zhB.classList.toggle("on", zh);
    zhPane.hidden = !zh;
    if (!zh) return;
    const text = prompt(), job = d().stamp?.job || "";
    clear(zhPane);
    zhPane.append(h("span", { class: "flabel" }, t("prompt.zh.title")));
    if (!text.trim()) { zhPane.append(h("p", { class: "hint" }, t("prompt.zh.empty"))); return; }
    if (hanCount(text) && !isEnglish(text)) { zhPane.append(h("div", { class: "pr-zh-t" }, s2t(text))); return; }
    const box = h("div", { class: "pr-zh-t" }, t("prompt.loading"));
    zhPane.append(box);
    if (!job) { box.textContent = t("prompt.zh.noJob"); return; }
    zhOf = job;
    try {
      const doc = await get(`/api/prompt/jobs/${encodeURIComponent(job)}`);
      if (zhOf !== job || dead) return;
      const full = doc.units.map((u) => u.zh_hant).filter(Boolean).join("\n\n||\n\n");
      box.textContent = full || t(store.get("settings")?.prefs?.translate === false ? "prompt.zh.offSetting" : "prompt.zh.noText");
      if (full && doc.units.map((u) => u.prompt.trim()).join("\n\n||\n\n") !== text.trim()) zhPane.append(h("p", { class: "hint" }, t("prompt.zh.old")));
    } catch (e) { box.textContent = errText(e); }
  }

  function placeholder() {
    body.placeholder(t(store.get("llm")?.configured === false ? "prompt.phOwn" : "prompt.ph"));
  }

  function drawCount() { count.textContent = prompt() ? t("prompt.chars", { n: [...prompt()].length }) : ""; }
  const slow = debounce(() => { if (!dead) { drawIssues(); if (zh) drawZh(); } }, 250);

  function draw() {
    if (dead) return;
    layout();
    drawCount();
    drawTags();
    drawFill();
    drawNeg();
    slow();
  }

  // ---- wiring ----
  offs.push(draftOf.on(ws, (draft, origin) => {
    if (origin !== "prompt" && origin !== "ai") body.sync(["apply", "undo", "reset"].includes(origin));      // asked for: also while the cursor is in the box
    draw();
    if (origin !== "prompt" && origin !== "ai") body.refresh();
  }));
  offs.push(check.on(ws, () => { draw(); body.refresh(); drawIssues(); }));
  offs.push(store.on("llm", placeholder));
  offs.push(check.watch(ws));
  const onInsert = (e) => { if (e.detail?.ws === ws) body.editor().insert(e.detail.text); };
  const onFocus = (e) => {
    const { ws: to, field = "" } = e.detail || {};
    if (to !== ws) return;
    if (field === "form.neg") { negBox.open = true; neg.focus(); }
    else if (field === "ai" || field.startsWith("ai.")) ai.open(field);
    else if (field === "form.prompt") { body.editor().focus(); panel.scrollIntoView({ block: "nearest" }); }
    else if (/^form\.looks\.\d+/.test(field)) openLooks(ws, Number(field.split(".")[2]));
  };
  window.addEventListener("h3:prompt-insert", onInsert);
  window.addEventListener("h3:focus", onFocus);
  offs.push(() => window.removeEventListener("h3:prompt-insert", onInsert), () => window.removeEventListener("h3:focus", onFocus));
  body.show("raw", []);
  placeholder();
  draw();

  return {
    unmount() {
      dead = true;
      slow.cancel();
      shutPeek?.();
      offs.forEach((x) => x && x());
      ai.unmount();
      body.unmount();
      panel.remove();
    },
  };
}
