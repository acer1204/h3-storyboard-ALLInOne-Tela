// Story film: settings form and the two confirmations (script, shot list).
import { t } from "../core/i18n.js";
import { s2t } from "../core/s2t.js";
import { get } from "../core/api.js";
import * as store from "../core/store.js";
import * as draft from "../core/draft.js";
import { toast } from "../core/ui.js";
import { E, put, btn, badge, fld, select, tick, input, area, seg, hint, errorBox, spinner, thumb, cardList, cardLabel, secs, pickFile, findingList, same, clone, dropZone, keepFocus } from "./util.js";
import { mountMedia, mountSettings, panel, reveal } from "./setup.js";
import { pictureToggle } from "./editor.js";
import { RATIOS } from "./doc.js";

const WS = "story";
const MAX = 200 * 1024;
const FIELDS = ["visual", "narrative", "genre"];
let choices = null;

const film = () => draft.get(WS).film_in || {};
const set = (key, v) => draft.patch(WS, `film_in.${key}`, v, "films");

// ------------------------------------------------------------------ settings

/** Choices that are up to the AI: marked so, or simply not made. The story alone is enough to start. */
const autos = (f) => [...new Set([...(f.auto || []), ...FIELDS.filter((k) => !f[k])])];

export function storyFill(d) {
  const f = d.film_in;
  f.auto = autos(f);
  // the start of the story, as the server names it
  d.title = d.title.trim() || f.title.trim() || (f.text.split("\n").map((x) => x.trim()).find(Boolean) || "").slice(0, 20);
}

export function storySetup(el, s) {
  const text = area(film().text, (v) => { set("text", v); count(); }, { rows: 9, max: 620, placeholder: t("films.story.text_ph"), label: t("films.story.text") });
  const size = E("span", { class: "hint" });
  const title = input(film().title, (v) => { set("title", v); draft.patch(WS, "title", v, "films"); }, { placeholder: t("films.story.title_ph"), maxlength: 80 });
  const wish = area(draft.get(WS).ai.wish, (v) => draft.patch(WS, "ai.wish", v, "films"), { rows: 2, placeholder: t("films.story.wish_ph"), label: t("films.story.wish") });
  const zone = E("div", { "data-field": "film_in.text" }, text);
  dropZone(zone, { onFiles: read, onText: (x) => { text.value = x; text.dispatchEvent(new Event("input")); } });
  async function read(list) {
    const f = list && list[0];
    if (!f) return;
    if (!/\.(txt|md|markdown)$/i.test(f.name)) return toast(t("films.story.bad_file"), { kind: "error" });
    if (f.size > MAX) return toast(t("films.story.too_long"), { kind: "error" });
    try { text.value = new TextDecoder("utf-8", { fatal: true }).decode(await f.arrayBuffer()).replace(/^\uFEFF/, ""); text.dispatchEvent(new Event("input")); }
    catch { toast(t("films.md.not_utf8"), { kind: "error" }); }
  }
  const bytes = () => new Blob([film().text]).size;
  function count() { size.textContent = t("films.ed.chars", { n: film().text.length }) + (bytes() > MAX ? " · " + t("films.story.too_long") : ""); size.classList.toggle("fm-bad", bytes() > MAX); }

  const dialogue = seg([["locked", t("films.story.dlg_locked")], ["free", t("films.story.dlg_free")], ["none", t("films.story.dlg_none")]], film().dialogue, (v) => { set("dialogue", v); hintD(); }, { label: t("films.story.dialogue") });
  const dHint = hint("");
  const hintD = () => { dHint.textContent = t(`films.story.dlg_hint_${film().dialogue}`); };

  const choiceBox = E("div"), allBtn = btn(t("films.story.all_auto"), allAuto);
  const length = input(String(film().seconds), (v) => set("seconds", Math.max(4, Math.min(1200, Math.round(Number(v)) || 60))), { type: "number", min: 4, max: 1200, step: 1 });
  const shots = input(film().shots ? String(film().shots) : "", (v) => set("shots", Math.max(0, Math.min(120, Math.round(Number(v)) || 0))), { type: "number", min: 0, max: 120, step: 1, placeholder: t("films.story.shots_auto") });
  const ratio = select(ratios().map((r) => [r, r]), draft.get(WS).form.ratio, (v) => draft.patch(WS, "form.ratio", v, "films"));

  const cards = E("div"), people = E("div", { class: "fm-people" });
  const setBox = E("div", { class: "fm-pset" });
  put(el, E("div", { class: "fm-setup" },
      panel(t("films.story.text"), t("films.story.text_hint"), zone, E("div", { class: "row" }, btn(t("films.story.file"), async () => read(await pickFile(".txt,.md,.markdown")), { ic: "upload" }), size),
        E("div", { class: "fm-g2 fm-gap" }, fld(t("films.story.name"), title), fld(t("films.story.dialogue"), E("div", null, dialogue.el, dHint)))),
      panel(t("films.story.cards"), t("films.story.cards_hint"), cards, people),
      panel(t("films.story.choices"), t("films.story.choices_hint"), E("div", { class: "row fm-allauto" }, allBtn), choiceBox),
      panel(t("films.story.size"), "", E("div", { class: "fm-g3" }, fld(t("films.story.seconds"), length, { field: "film_in.seconds" }), fld(t("films.story.shots"), shots, { field: "film_in.shots" }), fld(t("films.story.ratio"), ratio, { field: "form.ratio" })), E("div", { class: "fm-gap" }, fld(t("films.story.wish"), wish))),
    setBox));
  s.add(mountMedia(cards, { ws: WS, kinds: ["image"], roles: false }));
  s.add(mountSettings(setBox, { ws: WS, groups: ["common", "sampling", "output"], fold: true }));
  mountPeople(people, s);
  s.listen(window, "h3:focus", (ev) => { if (ev.detail && ev.detail.ws === WS) reveal(el, ev.detail.field); });

  async function load() {
    if (!choices) {
      put(choiceBox, spinner());
      try { choices = await get("/api/films/choices"); } catch (e) { put(choiceBox, errorBox(e, load)); return; }
    }
    drawChoices();
  }
  function allAuto() {
    draft.patch(WS, "film_in", { ...film(), ...Object.fromEntries([...FIELDS, "style"].map((k) => [k, ""])), auto: [...new Set([...(film().auto || []), ...FIELDS, "style"])] }, "films");
    if (choices) drawChoices();
  }
  function drawChoices() {
    const f = film(), release = choices.release.filter((c) => c.id === "single" || c.id === f.release);
    const sig = JSON.stringify([f.visual, f.narrative, f.genre, f.auto, f.style, f.release]);
    if (choiceBox._sig === sig && choiceBox.childElementCount) return;
    const had = choiceBox.contains(document.activeElement) ? document.activeElement.dataset.k : "";
    choiceBox._sig = sig;
    allBtn.parentElement.hidden = [...FIELDS, "style"].every((k) => autos(f).includes(k));
    // only one form of release exists so far; a question with one answer is none
    put(choiceBox, FIELDS.map((k) => choiceField(k)), styleField(), release.length > 1 ? fld(t("films.story.release"), E("div", { class: "fm-chips" },
      release.map((c) => chip(c, f.release === c.id, () => set("release", c.id), c.id === "single" ? "" : t("films.story.later"), "release")))) : null);
    if (had) { const b = choiceBox.querySelector(`[data-k="${CSS.escape(had)}"]`); if (b) b.focus(); }
  }
  function chip(c, on, run, why, field) {
    const name = s2t(c.name || c.id);
    return E("button", { type: "button", class: "fchip fm-choice" + (on ? " on" : ""), "aria-pressed": String(on), disabled: !!why, title: why || s2t(c.hint || ""), data: { k: `${field}:${c.id}` }, on: { click: () => { run(); drawChoices(); } } }, name);
  }
  function choiceField(k) {
    const f = film(), auto = autos(f).includes(k), now = choices[k].find((c) => c.id === f[k]);
    const pick = (id) => { draft.patch(WS, "film_in", { ...film(), [k]: id, auto: (film().auto || []).filter((x) => x !== k) }, "films"); };
    const list = [...choices[k]];
    if (!list.some((c) => c.id === "custom")) list.push({ id: "custom", name: t("films.story.custom") });
    const kids = [E("div", { class: "fm-chips" }, chip({ id: "auto", name: t("films.story.auto") }, auto, () => draft.patch(WS, "film_in", { ...film(), [k]: "", auto: [...new Set([...(film().auto || []), k])] }, "films"), "", k),
      list.map((c) => chip(c.id === "custom" ? { ...c, name: c.name || t("films.story.custom") } : c, !auto && f[k] === c.id, () => pick(c.id), "", k)))];
    if (!auto && f[k] === "custom") {
      const c = (f.custom && f.custom[k]) || { label: "", detail: "" };
      kids.push(E("div", { class: "fm-g2 fm-gap" }, input(c.label, (v) => set(`custom.${k}.label`, v), { placeholder: t("films.story.custom_label"), "aria-label": t("films.story.custom_label"), maxlength: 60 }),
        input(c.detail, (v) => set(`custom.${k}.detail`, v), { placeholder: t("films.story.custom_detail"), "aria-label": t("films.story.custom_detail"), maxlength: 400 })));
    } else if (now && now.hint) kids.push(hint(s2t(now.hint)));
    return fld(t(`films.story.${k}`), E("div", null, kids), { field: `film_in.${k}` });
  }
  function styleField() {
    const f = film(), auto = (f.auto || []).includes("style");
    const pick = (id) => draft.patch(WS, "film_in", { ...film(), style: id, auto: (film().auto || []).filter((x) => x !== "style") }, "films");
    return fld(t("films.story.style"), E("div", null, E("div", { class: "fm-chips" }, chip({ id: "auto", name: t("films.story.auto") }, auto, () => draft.patch(WS, "film_in", { ...film(), style: "", auto: [...new Set([...(film().auto || []), "style"])] }, "films"), "", "style"),
      chip({ id: "", name: t("films.story.style_none") }, !auto && !f.style, () => pick(""), "", "style"), (choices.style || []).filter((c) => c.id).map((c) => chip(c, !auto && f.style === c.id, () => pick(c.id), "", "style"))), hint(t("films.story.style_hint"))), { field: "film_in.style" });
  }

  s.add(draft.on(WS, (d, origin) => {
    if (origin === "films") return;
    text.set(film().text); title.set(film().title); wish.set(d.ai.wish);
    length.set(String(film().seconds)); shots.set(film().shots ? String(film().shots) : ""); if (document.activeElement !== ratio) ratio.value = d.form.ratio;
    dialogue.set(film().dialogue); count(); hintD();
    if (choices && !choiceBox.contains(document.activeElement)) drawChoices();
  }));
  count(); hintD(); load();

  return {
    reason() {
      const f = film(), miss = [];
      if (!f.text.trim()) miss.push(t("films.story.text"));
      if (bytes() > MAX) return t("films.story.too_long");
      for (const k of FIELDS) {
        if (autos(f).includes(k)) continue;
        if (f[k] === "custom" && !((f.custom && f.custom[k] && f.custom[k].label) || "").trim()) miss.push(`${t(`films.story.${k}`)}（${t("films.story.custom_label")}）`);
      }
      return miss.length ? t("films.why.missing", { list: miss.join("、") }) : "";
    },
  };
}

function ratios() {
  const c = store.get("catalog");
  const list = (c && c.catalog && c.catalog.ratios) || RATIOS;
  return list.filter((r) => RATIOS.includes(r));
}

/** Name and kind of every picture card; the story uses the names. */
function mountPeople(el, s) {
  let sig = "";
  function draw() {
    const cards = draft.get(WS).cards, list = cardList(cards);
    const now = JSON.stringify(list.map(([k, , c]) => [k, c.file.path, c.role]));
    if (now === sig) return;
    sig = now;
    put(el, list.length ? hint(t("films.story.names_hint")) : hint(t("films.story.no_cards")), list.map(([k, n, c]) => {
      const name = input(c.desc, (v) => draft.patch(WS, `cards.${k}.desc`, v, "films"), { placeholder: t("films.story.card_name"), "aria-label": `${t("films.card.image", { n })} ${t("films.story.card_name")}`, maxlength: 60, "data-field": `cards.${k}.desc` });
      const role = select([["", t("films.role.auto")], ["person", t("films.role.person")], ["face", t("films.role.face")], ["sheet", t("films.role.sheet")], ["scene", t("films.role.scene")], ["object", t("films.role.object")], ["style", t("films.role.style")], ["storyboard", t("films.role.storyboard")], ["other", t("films.role.other")]], c.role, (v) => draft.patch(WS, `cards.${k}.role`, v, "films"), { "aria-label": t("films.story.role") });
      return E("div", { class: "fm-person" }, thumb(c.file, { w: 160 }), E("b", { text: String(n) }), name, role);
    }));
  }
  s.add(draft.on(WS, draw));
  draw();
}

// ------------------------------------------------------------------ question 1: script

export function askScript(el, { job, data, changed }) {
  const script = data.script, off = [];
  const start = job.input.draft.cards || {};
  let useNow = !!data.cards;                         // an answer that was left open keeps its choice
  let kept = data.cards ? clone(data.cards) : null;  // and its pictures: the setup page may hold those of another story by now
  const chosen = () => kept || draft.get(WS).cards;
  const cards = () => (useNow ? chosen() : start);
  const upd = () => changed();
  const list = (a) => (Array.isArray(a) ? a : []);

  const castBox = E("div"), sceneBox = E("div"), mediaBox = E("div", { hidden: true }), missBox = E("div");
  const cardOptions = () => [["0", t("films.ask.no_card")], ...cardList(cards()).map(([k, n, c]) => [String(n), cardLabel(k, c)])];
  const cardSelect = (o) => select(cardOptions(), String(o.card || 0), (v) => { o.card = Number(v) || null; upd(); });

  function drawCast() {
    const name = (c, label) => fld(label, input(c.name, (v) => { c.name = v; upd(); })), card = (c) => fld(t("films.ask.card"), cardSelect(c));
    put(castBox, E("div", { class: "fm-rows" }, list(script.cast).map((c) => E("div", { class: "fm-row3" }, name(c, t("films.ask.person")), card(c), fld(t("films.ask.voice"), input(c.voice, (v) => { c.voice = v; upd(); })))),
      list(script.places).map((c) => E("div", { class: "fm-row3" }, name(c, t("films.ask.place")), card(c)))));
  }
  function drawMissing() {
    const miss = list(script.missing_cards);
    put(missBox, miss.length ? E("div", { class: "fm-note" }, E("b", { text: t("films.ask.missing") }), E("ul", null, miss.map((m) => E("li", { text: `${s2t(m.name)}${m.why ? `：${s2t(m.why)}` : ""}` })))) : null,
      E("div", { class: "row" }, btn(t(mediaBox.hidden ? "films.ask.add_cards" : "films.ask.hide_cards"), () => { mediaBox.hidden = !mediaBox.hidden; if (!mediaBox.hidden && !media) media = mountMedia(mediaBox, { ws: WS, kinds: ["image"], roles: false }); drawMissing(); }, { ic: "image" }), useBox));
    useBox.box.checked = useNow; useBox.hidden = !useNow && same(draft.get(WS).cards, start);
  }
  let media = null;
  const useBox = tick(t("films.ask.use_cards"), false, (on) => { useNow = on; kept = null; drawCast(); upd(); });

  const who = () => [["", t("films.ask.nobody")], ...list(script.cast).map((c) => [c.id, c.name || c.id])];
  function drawScenes() {
    put(sceneBox, list(script.scenes).map((sc, i) => {
      const beats = E("div", { class: "fm-rows" }), style = actionStyle(sc);
      style.hidden = !sc.has_action;
      const drawBeats = () => put(beats, list(sc.beats).map((b, k) => E("div", { class: "fm-beat" }, select(who(), b.who || "", (v) => { b.who = v; upd(); }, { "aria-label": t("films.ask.who") }),
        area(b.do, (v) => { b.do = v; upd(); }, { rows: 1, label: t("films.ask.do"), placeholder: t("films.ask.do") }),
        E("div", { class: "fm-line" }, area(b.line, (v) => { b.line = v; upd(); }, { rows: 1, label: t("films.ask.line"), placeholder: t("films.ask.line"), readOnly: !!b.locked && !!b.line }), b.locked && b.line ? badge(t("films.ask.locked"), "mut", t("films.ask.locked_why")) : null),
        btn("", () => { sc.beats.splice(k, 1); drawBeats(); upd(); }, { ic: "close", title: t(b.locked && b.line ? "films.ask.locked_why" : "films.ask.del_beat"), cls: "fm-icon", disabled: !!b.locked && !!b.line }))),
      E("div", null, btn(t("films.ask.add_beat"), () => { sc.beats = [...list(sc.beats), { who: "", do: "", line: "", locked: false }]; drawBeats(); upd(); }, { ic: "plus" })));
      drawBeats();
      return E("section", { class: "panel fm-scene" }, E("div", { class: "fm-edhead" }, E("b", { text: t("films.ask.scene", { n: i + 1 }) }), E("span", { class: "hint", text: list(sc.source).length ? t("films.ask.source", { list: sc.source.join("、") }) : "" })),
        E("div", { class: "fm-g2" }, fld(t("films.ask.place"), select([["", "—"], ...list(script.places).map((p) => [p.id, p.name || p.id])], sc.place || "", (v) => { sc.place = v; upd(); })),
          fld(t("films.ask.action"), E("div", { class: "fm-g2 fm-tight" }, tick(t("films.ask.has_action"), !!sc.has_action, (on) => { sc.has_action = on; style.hidden = !on; upd(); }), style))),
        fld(t("films.ask.summary"), area(sc.summary, (v) => { sc.summary = v; upd(); }, { rows: 2 })), fld(t("films.ask.beats"), beats));
    }));
  }
  function actionStyle(sc) {
    const styles = ((choices && choices.style) || []).filter((c) => c.id).map((c) => [c.id, s2t(c.name)]);
    return select([["", t("films.ask.style_none")], ...styles], sc.action_style || "", (v) => { sc.action_style = v; upd(); }, { "aria-label": t("films.story.style") });
  }

  const readable = () => [{ title: t("films.ask.approach"), lines: [script.creative_approach] },
    { title: t("films.ask.cast"), lines: [...list(script.cast).map((c) => [c.name, c.voice].filter(Boolean).join("：")), ...list(script.places).map((p) => p.name)] },
    ...list(script.scenes).map((sc, i) => ({ title: t("films.ask.scene", { n: i + 1 }), lines: [sc.summary, ...list(sc.beats).map((b) => said((list(script.cast).find((c) => c.id === b.who) || {}).name, b.do, b.line))] }))];

  put(el, panel(t("films.ask.approach"), "", area(script.creative_approach, (v) => { script.creative_approach = v; upd(); }, { rows: 3, label: t("films.ask.approach") }), script.analysis ? E("details", { class: "fm-more" }, E("summary", { text: t("films.ask.analysis") }), E("p", { class: "fm-long", text: s2t(script.analysis) })) : null),
    panel(t("films.ask.cast"), t("films.ask.cast_hint"), castBox, missBox, mediaBox), E("h2", { class: "fm-h2", text: t("films.ask.scenes") }), sceneBox);
  drawCast(); drawMissing(); drawScenes();
  if (!choices) get("/api/films/choices").then((c) => { choices = c; if (!sceneBox.contains(document.activeElement)) drawScenes(); }).catch(() => { /* the ids stay as they are */ });
  let seen = JSON.stringify(Object.entries(draft.get(WS).cards).map(([k, c]) => [k, c.file]));
  off.push(draft.on(WS, (d) => {
    const now = JSON.stringify(Object.entries(d.cards).map(([k, c]) => [k, c.file]));
    if (now === seen) return;
    seen = now;
    if (!mediaBox.hidden) { kept = null; useNow = true; useBox.box.checked = true; }
    useBox.hidden = !useNow && same(d.cards, start);
    if (useNow && !castBox.contains(document.activeElement)) { drawCast(); upd(); }
  }));
  return { value: () => ({ script, cards: useNow && !same(chosen(), start) ? clone(chosen()) : null }), zh: readable, unmount() { off.forEach((f) => f()); if (media) media.unmount(); } };
}

/** One line of the script as a sentence. */
const said = (who, does, line) => [who, [does, line && `「${line}」`].filter(Boolean).join(" ")].filter(Boolean).join("：");

// ------------------------------------------------------------------ question 2: shots

export function askShots(el, { job, data, changed }) {
  const shots = data.shots, cards = job.input.draft.cards || {}, target = Number(job.input.draft.film_in && job.input.draft.film_in.seconds) || 0;
  const cast = castOf(job), total = E("div", { class: "fm-total", role: "status" }), box = E("div"), found = new Map();
  const nums = cardList(cards).map((x) => x[1]), name = (who) => (cast.find((c) => c[0] === who) || [who, who])[1];
  const upd = () => { sum(); changed(); };
  function sum() {
    const len = shots.reduce((a, s) => a + (Number(s.seconds) || 0), 0);
    put(total, E("b", { text: t("films.ask.total", { n: shots.length, len: secs(len) }) }), target ? E("span", { class: Math.abs(len - target) > target * 0.05 ? "fm-warn" : "hint", text: t("films.ask.target", { len: secs(target) }) }) : null);
  }
  const speaker = () => [["", t("films.ask.speaker")], ...cast];
  function subRow(shot, sub, k, redraw) {
    const line = sub.line || {};
    const say = (key, v) => { sub.line = { who: "", text: "", tone: "", offscreen: false, ...(sub.line || {}), [key]: v }; if (!sub.line.text && !sub.line.who) sub.line = null; upd(); };
    return E("div", { class: "fm-sub" }, E("div", { class: "fm-g3 fm-tight" }, fld(t("films.ask.at"), input(String(sub.at ?? 0), (v) => { sub.at = Math.max(0, Number(v) || 0); upd(); }, { type: "number", min: 0, step: 0.1 })),
      fld(t("films.ask.focus"), select([["", "—"], ...cast, ...(sub.focus && !cast.some((c) => c[0] === sub.focus) ? [[sub.focus, sub.focus]] : [])], sub.focus || "", (v) => { sub.focus = v; upd(); })), fld(t("films.ask.camera"), input(sub.camera, (v) => { sub.camera = v; upd(); }))),
    fld(t("films.ask.do"), area(sub.action, (v) => { sub.action = v; upd(); }, { rows: 2 })),
    E("div", { class: "fm-saying" }, select(speaker(), line.who || "", (v) => say("who", v), { "aria-label": t("films.ask.speaker") }), area(line.text, (v) => say("text", v), { rows: 1, label: t("films.ask.line"), placeholder: t("films.ask.line") }),
      input(line.tone, (v) => say("tone", v), { "aria-label": t("films.ask.tone"), placeholder: t("films.ask.tone") }), tick(t("films.ask.offscreen"), !!line.offscreen, (on) => say("offscreen", on)),
      btn("", () => { shot.sub.splice(k, 1); redraw(); upd(); }, { ic: "close", title: t("films.ask.del_sub"), cls: "fm-icon", disabled: shot.sub.length < 2 })));
  }
  function row(shot, i) {
    const subs = E("div", { class: "fm-rows" });
    const redraw = () => put(subs, (shot.sub || []).map((x, k) => subRow(shot, x, k, redraw)), E("div", null, btn(t("films.ask.add_sub"), () => { shot.sub = [...(shot.sub || []), { at: Math.round((shot.seconds || 5) / 2), focus: "", camera: "", action: "", line: null }]; redraw(); upd(); }, { ic: "plus" })));
    const pics = E("div", { class: "fm-pics" });
    const drawPics = () => keepFocus(pics, () => put(pics, nums.length ? [...new Set([...nums, ...(shot.cards || [])])].sort((a, b) => a - b).map((n) => pictureToggle(n, cards, (shot.cards || []).includes(n), (on) => {
      shot.cards = on ? [...(shot.cards || []), n].sort((a, b) => a - b) : (shot.cards || []).filter((x) => x !== n); drawPics(); upd();
    })) : hint(t("films.ask.t2v"))));
    drawPics(); redraw();
    const joinHint = hint(""), tell = () => { joinHint.textContent = t(i === 0 ? "films.ask.join_first" : shot.join === "接续" ? "films.ed.how_cont" : "films.ed.how_cut"); };
    const join = seg([["硬切", t("films.ed.join_cut")], ["接续", t("films.ed.join_cont")]], shot.join || "硬切", (v) => { shot.join = v; tell(); upd(); }, { label: t("films.ask.join") });
    tell();
    if (i === 0) join.el.querySelectorAll("button").forEach((b, k) => { b.disabled = k > 0; });
    const lines = (shot.sub || []).map((x) => x.line && x.line.text).filter(Boolean).join(" ／ ");
    const head = E("summary", { class: "fm-shothead" }, E("b", { text: String(i + 1).padStart(2, "0") }), E("span", { class: "fm-grow" }, E("span", { class: "fm-shottitle", text: s2t(shot.title || (shot.sub && shot.sub[0] && shot.sub[0].action) || shot.id) }), lines ? E("small", { text: `「${lines}」` }) : null),
      i > 0 && shot.join === "接续" ? badge(t("films.ed.join_cont"), "mut", t("films.ed.how_cont")) : null, badge(secs(shot.seconds), shot.seconds > 10 || shot.seconds < 4 ? "warn" : "mut"));
    const d = E("details", { class: "panel fm-shot", open: open.has(shot), data: { row: shot.id } }, head, (found.get(i + 1) || []).length ? findingList(found.get(i + 1)) : null,
      E("div", { class: "row fm-shottools" }, btn("", () => swap(i, -1), { ic: "up", title: t("films.ed.move_up"), cls: "fm-icon", disabled: i === 0 }), btn("", () => swap(i, 1), { ic: "down", title: t("films.ed.move_down"), cls: "fm-icon", disabled: i === shots.length - 1 }),
        btn(t("films.ask.add_shot"), () => { const x = { id: freeId(), scene: shot.scene, title: "", seconds: 5, cards: [...(shot.cards || [])], join: "硬切", join_reason: "", start_state: "", end_state: "", soundscape: "", music: "", sub: [{ at: 0, focus: "", camera: "", action: "", line: null }] }; shots.splice(i + 1, 0, x); open.add(x); draw(); upd(); }, { ic: "plus" }),
        btn(t("films.ask.del_shot"), () => { shots.splice(i, 1); if (shots[0]) shots[0].join = "硬切"; draw(); upd(); }, { ic: "trash", disabled: shots.length < 2 })),
      E("div", { class: "fm-g3" }, fld(t("films.ask.shot_title"), input(shot.title, (v) => { shot.title = v; upd(); })), fld(t("films.ask.seconds"), input(String(shot.seconds), (v, b) => { shot.seconds = Math.max(1, Math.min(30, Number(v) || 5)); b.value = shot.seconds; upd(); }, { type: "number", min: 1, max: 30, step: 0.1 })), fld(t("films.ask.join"), E("div", null, join.el, joinHint, i > 0 && shot.join_reason ? hint(t("films.ask.join_why", { why: s2t(shot.join_reason) })) : null))),
      fld(t("films.ed.pictures"), pics),
      E("div", { class: "fm-g2" }, fld(t("films.ask.start_state"), area(shot.start_state, (v) => { shot.start_state = v; upd(); }, { rows: 2 })), fld(t("films.ask.end_state"), area(shot.end_state, (v) => { shot.end_state = v; upd(); }, { rows: 2 })), fld(t("films.ask.soundscape"), input(shot.soundscape, (v) => { shot.soundscape = v; upd(); })), fld(t("films.ask.music"), input(shot.music, (v) => { shot.music = v; upd(); }))),
      fld(t("films.ask.subs"), subs));
    d.addEventListener("toggle", () => { if (d.open) open.add(shot); else open.delete(shot); });
    return d;
  }
  const open = new Set();
  const freeId = () => { let n = shots.length + 1, id; do id = "S" + String(n++).padStart(3, "0"); while (shots.some((s) => s.id === id)); return id; };
  function swap(i, dir) { const [x] = shots.splice(i, 1); shots.splice(i + dir, 0, x); if (shots[0]) shots[0].join = "硬切"; draw(); upd(); }
  function draw() { keepFocus(box, () => put(box, shots.map(row))); sum(); }
  put(el, E("div", { class: "row fm-totalrow" }, total, E("span", { class: "fsep" }), btn(t("films.ask.open_all"), () => { const all = open.size === shots.length; open.clear(); if (!all) shots.forEach((x) => open.add(x)); draw(); }, { ic: "eye" })), box);
  draw();
  return {
    value: () => ({ shots }),
    zh: () => shots.map((x, i) => ({ title: `${String(i + 1).padStart(2, "0")} ${x.title || ""} · ${secs(x.seconds)}`, lines: [
      ...["start_state", "end_state", "soundscape", "music"].filter((k) => x[k]).map((k) => `${t(`films.ask.${k}`)}：${x[k]}`),
      ...(x.sub || []).map((b) => said(name(b.focus), b.action, b.line && b.line.text))] })),
    findings(list) { found.clear(); for (const f of list) if (f.block || f.unit) { const n = f.block || f.unit; found.set(n, [...(found.get(n) || []), { ...f, block: null }]); if (shots[n - 1]) open.add(shots[n - 1]); } draw(); },
    unmount() {},
  };
}

/** People of the confirmed script as [id, name]; the stored steps hold it. */
function castOf(job) {
  let out = [];
  for (const st of Object.values(job.steps || {})) {
    const o = (st && st.out) || {}, sc = [o, o.script, o.data && o.data.script].find((x) => x && Array.isArray(x.cast));
    if (sc) out = sc.cast.map((c) => [c.id, s2t(c.name || c.id)]);
  }
  return out;
}
