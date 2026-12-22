// AI 撰寫: wish, writing profile, options, dry-run plan, and the prompt job of this workspace.
import { h, clear, debounce } from "../core/dom.js";
import { t } from "../core/i18n.js";
import { s2t } from "../core/s2t.js";
import { post } from "../core/api.js";
import * as store from "../core/store.js";
import * as draftOf from "../core/draft.js";
import * as check from "../core/check.js";
import { go } from "../core/router.js";
import { icon } from "../core/icons.js";
import { LANGS } from "./vocab.js";
import { btn, lock, relabel, sw, seg, field, select, note, isFrame, llmStatus, skillStatus, llmWhy, errText } from "./bits.js";
import { startPromptJob, mountPromptJob, isActive } from "./job.js";

const WISH_MAX = 4000;
const SEEN = "h3tela.promptSeen";
const seen = () => { try { return JSON.parse(localStorage.getItem(SEEN)) || []; } catch { return []; } };
const markSeen = (id) => { try { localStorage.setItem(SEEN, JSON.stringify([...seen().filter((x) => x !== id), id].slice(-60))); } catch { /* full or closed */ } };

/** What the box held when the AI was asked, per job: its text goes in by itself only where nothing of the user is lost. */
const FILL = "h3tela.promptFill", OURS = "h3tela.promptOurs";
const read = (key) => { try { return JSON.parse(localStorage.getItem(key)) || {}; } catch { return {}; } };
const write_ = (key, value) => { try { localStorage.setItem(key, JSON.stringify(Object.fromEntries(Object.entries(value).slice(-20)))); } catch { /* full or closed */ } };

/** Asks the AI for the prompt of a workspace. The text goes into the box by itself when that holds nothing of the user. */
export async function startWriting(ws) {
  await draftOf.flush(ws);
  const now = draftOf.get(ws).form.prompt || "", id = await startPromptJob("single", ws);
  if (id && (!now.trim() || now === read(OURS)[ws])) write_(FILL, { ...read(FILL), [id]: now });
  return id;
}

/** Newest writing job of a workspace that the user has not closed; jobs of 生成清單 cards are shown there. */
function currentJob(ws) {
  const hidden = seen(), own = store.get(`prompt.job.${ws}`);
  if (own && !hidden.includes(own)) return own;
  const rows = [...(store.get("promptJobs")?.values() || [])]
    .filter((r) => r.ws === ws && r.kind === "single" && !r.item && !hidden.includes(r.id) && (!r.ended || Date.now() - r.ended < 12 * 3600e3))
    .sort((a, b) => b.created - a.created);
  return rows[0]?.id || "";
}

export function mountAI(el, { ws }) {
  const d = () => draftOf.get(ws);
  const set = (key, value) => draftOf.patch(ws, `ai.${key}`, value, "ai");
  const offs = [];
  let llm = null, skills = null, plan = null, planErr = "", planSig = "", jobId = "", job = null, state = "", dead = false, starting = false;

  // ---- head ----
  const chip = h("span", { class: "badge b-mut" });
  const box = h("details", { class: "panel pr-ai", open: true, "data-field": "ai" },
    h("summary", { class: "pr-ai-h" }, h("h3", null, t("prompt.ai.title")), h("span", { class: "pr-grow" }), chip, icon("down", 16)));
  el.append(box);

  // ---- wish ----
  const count = h("span", { class: "hint pr-num" });
  const wish = h("textarea", { class: "area pr-wish", rows: 3, maxlength: WISH_MAX, "aria-label": t("prompt.ai.wish") });
  const grow = () => { if (!wish.offsetParent) return; wish.style.height = "auto"; wish.style.height = `${Math.min(wish.scrollHeight + 2, 360)}px`; };
  wish.addEventListener("input", () => { set("wish", wish.value); counted(); grow(); });
  const counted = () => { count.textContent = wish.value.length > WISH_MAX * 0.8 ? `${wish.value.length} / ${WISH_MAX}` : ""; };

  // ---- profile ----
  const profileHost = h("div");
  const why = h("p", { class: "hint pr-why" });

  // ---- options ----
  const dance = sw(false, t("prompt.ai.dance"), (v) => set("dance", v), "ai.dance");
  const inText = sw(true, t("prompt.ai.looks"), (v) => set("looks_in_text", v), "ai.looks_in_text");
  const mouth = seg([["source", t("prompt.ai.mouth.source")], ["closed", t("prompt.ai.mouth.closed")]], "source", (v) => set("mouth", v), t("prompt.ai.mouth"));
  const say = seg([["none", t("prompt.ai.say.none")], ["free", t("prompt.ai.say.free")], ["locked", t("prompt.ai.say.locked")]], "none", (v) => { set("dialogue", v); if (v === "locked" && !d().ai.lines.length) addLine(); }, t("prompt.ai.say"));
  const lang = seg([["zh", t("prompt.ai.lang.zh")], ["en", t("prompt.ai.lang.en")]], "zh", (v) => set("lang", v), t("prompt.ai.lang"));
  const tries = select([["0", t("prompt.ai.tries.0")], ["1", t("prompt.ai.tries.n", { n: 1 })], ["2", t("prompt.ai.tries.n", { n: 2 })]], "2", (v) => set("retries", Number(v)), t("prompt.ai.tries"));
  const back = h("input", { class: "inp", type: "text", maxlength: 500, placeholder: t("prompt.ai.backPh"), "aria-label": t("prompt.ai.back") });
  back.addEventListener("input", () => set("background", back.value));
  const fMouth = field(t("prompt.ai.mouth"), mouth.el, { path: "ai.mouth" });
  const fSay = field(t("prompt.ai.say"), say.el, { path: "ai.dialogue" });
  const fLang = field(t("prompt.ai.lang"), lang.el, { path: "ai.lang" });
  const fTries = field(t("prompt.ai.tries"), tries, { path: "ai.retries" });
  const fBack = field(t("prompt.ai.back"), back, { path: "ai.background", hint: t("prompt.ai.backHint") });

  // ---- locked lines ----
  const rows = h("div", { class: "pr-lines-in" });
  const lines = h("div", { class: "pr-lines", "data-field": "ai.lines" }, h("p", { class: "hint" }, t("prompt.lines.hint")), rows,
    btn(t("prompt.lines.add"), () => { addLine(); rows.lastElementChild?.querySelector("input")?.focus(); }, { ic: "plus" }));
  let lineCount = -1;
  function addLine() { set("lines", [...d().ai.lines, { speaker: "", text: "", lang: "Chinese" }]); update(); }
  function drawLines() {
    const now = d().ai.lines;
    if (now.length !== lineCount) {
      lineCount = now.length;
      clear(rows);
      now.forEach((_, i) => {
        const change = (key, v) => set("lines", d().ai.lines.map((x, k) => (k === i ? { ...x, [key]: v } : x)));
        const who = h("input", { class: "inp", type: "text", maxlength: 40, placeholder: t("prompt.lines.who"), "aria-label": t("prompt.lines.who") });
        who.addEventListener("input", () => change("speaker", who.value));
        const text = h("input", { class: "inp", type: "text", maxlength: 500, placeholder: t("prompt.lines.text"), "aria-label": `${t("prompt.lines.text")} ${i + 1}` });
        text.addEventListener("input", () => change("text", text.value));
        const l = select(LANGS.map((x) => [x, t(`prompt.lang.${x}`)]), "Chinese", (v) => change("lang", v), t("prompt.lines.lang"));
        const kill = h("button", { type: "button", class: "pr-ib", title: t("prompt.lines.remove"), "aria-label": `${t("prompt.lines.remove")} ${i + 1}`, onclick: () => { set("lines", d().ai.lines.filter((x, k) => k !== i)); update(); } }, icon("trash", 15));
        rows.append(h("div", { class: "pr-line" }, h("span", { class: "pr-num" }, String(i + 1)), who, text, l, kill));
      });
    }
    now.forEach((x, i) => {
      const [who, text] = rows.children[i].querySelectorAll("input"), l = rows.children[i].querySelector("select");
      if (document.activeElement !== who) who.value = x.speaker;
      if (document.activeElement !== text) text.value = x.text;
      l.value = x.lang;
    });
  }

  // ---- plan, start, job ----
  const planNotes = h("div", { "aria-live": "polite" });
  const setup = h("div"), aside = h("div");
  const go_ = btn(t("prompt.ai.write"), () => write(), { ic: "magic", kind: "primary", mini: false });
  const goWhy = h("span", { class: "hint" });
  const facts = h("div");
  const see = h("details", { class: "pr-more" }, h("summary", null, t("prompt.ai.see")), facts);
  see.addEventListener("toggle", () => { if (see.open) drawFacts(); });
  const jobHost = h("div");
  const credit = h("p", { class: "hint pr-credit" });

  const inside = h("div");
  const opts = h("details", { class: "pr-more" }, h("summary", null, t("prompt.ai.options")), h("div", { class: "pr-ai-b" },
    h("div", { class: "fld", "data-field": "ai.profile" }, h("span", { class: "flabel" }, t("prompt.ai.profile")), profileHost, why),
    h("div", { class: "row pr-sws" }, dance.el, inText.el), h("div", { class: "pr-opts" }, fMouth, fLang, fTries), inside, see, credit));
  box.append(h("div", { class: "pr-ai-b" }, setup,
    h("div", { class: "fld", "data-field": "ai.wish" }, h("p", { class: "hint" }, t("prompt.ai.how")), wish, count),
    fSay, lines, aside, planNotes, h("div", { class: "row pr-go" }, go_, goWhy), jobHost, opts));

  async function write() {
    if (starting) return;
    starting = true;
    lock(go_, t("prompt.why.wait"));
    try {
      if (await startWriting(ws)) showJob();
    } finally { starting = false; update(); }
  }

  function showJob() {
    const id = currentJob(ws);
    if (id === jobId) return;
    job?.unmount();
    job = null;
    jobId = id;
    state = "";
    if (!id) { update(); return; }
    state = "queued";
    job = mountPromptJob(jobHost, {
      id,
      onState: (j) => {
        const was = state;
        state = j?.state || "";
        if (!j) { markSeen(id); store.set(`prompt.job.${ws}`, ""); showJob(); }
        else if (was !== state) update();
      },
      auto: () => {
        const { [id]: was, ...rest } = read(FILL);
        if (was === undefined) return false;
        write_(FILL, rest);
        return (d().form.prompt || "") === was;
      },
      onApply: () => { write_(OURS, { ...read(OURS), [ws]: d().form.prompt }); update(); },
      onClose: () => { markSeen(id); store.set(`prompt.job.${ws}`, ""); showJob(); },
    });
    update();
  }

  function drawProfiles() {
    clear(profileHost);
    const now = d().ai.profile || "auto";
    if (!skills || skills.error) { profileHost.append(select([["auto", t("prompt.ai.auto")]], "auto", () => {}, t("prompt.ai.profile"))); return; }
    const list = (skills.profiles || []).filter((p) => p.modes.includes(d().form.mode));
    const items = [["auto", plan?.profile_name && now === "auto" ? t("prompt.ai.autoIs", { name: s2t(plan.profile_name) }) : t("prompt.ai.auto")],
      ...list.map((p) => [p.id, withSkill(p), p.status === "ok" ? "" : p.status === "later" ? t("prompt.ai.later") : s2t(p.reason || t("prompt.ai.locked"))])];
    if (!items.some(([id]) => id === now)) items.push([now, now]);
    profileHost.append(select(items, now, (v) => { set("profile", v); update(); }, t("prompt.ai.profile")));
  }

  /** 寫法 with the skill it comes from; the two differ, for example 首尾幀 has no skill of its own. */
  function withSkill(p) {
    const skill = (skills.skills || []).find((x) => x.id === p.skill);
    return skill ? t("prompt.ai.withSkill", { name: s2t(p.name), skill: s2t(skill.title) }) : s2t(p.name);
  }

  function drawSetup() {
    clear(setup);
    clear(credit);
    if (skills?.error) setup.append(note("err", h("span", null, t("prompt.skills.error", { text: skills.error })), btn(t("prompt.retry"), () => load(true), { ic: "refresh" })));
    else if (skills && !skills.ok) setup.append(note("err", h("span", null, skills.message || t("prompt.skills.missing")), btn(t("prompt.toSettings"), () => go("settings", { sub: "skills" }), { ic: "settings" })));
    const w = llm ? llmWhy(llm) : "";
    if (llm && w && store.get("online") !== false) {
      setup.append(note(llm.configured === false ? "info" : "err", h("span", null, w),
        llm.configured === false ? btn(t("prompt.toSettings"), () => go("settings", { sub: "service" }), { ic: "settings" }) : btn(t("prompt.retry"), () => load(true), { ic: "refresh" })));
    }
    chip.className = `badge ${!llm ? "b-mut" : w ? (llm.configured === false ? "b-mut" : "b-err") : llm.tier === "lean" ? "b-warn" : "b-ok"}`;
    chip.textContent = !llm ? t("prompt.loading") : w ? t(llm.configured === false ? "prompt.llm.unset" : "prompt.llm.off") : t(llm.tier === "lean" ? "prompt.llm.lean" : "prompt.llm.ok");
    chip.title = llm && !w ? `${llm.model || ""} · ${t("prompt.job.ctx", { n: llm.n_ctx })}` : "";
    const id = (skills?.profiles || []).find((p) => p.id === plan?.profile)?.skill, skill = (skills?.skills || []).find((x) => x.id === id);
    if (skill) credit.append(t("prompt.ai.credit", { title: s2t(skill.title), version: skill.version, author: skill.author, terms: s2t(skill.terms) }));
  }

  function drawPlan() {
    clear(planNotes);
    why.textContent = plan && !planErr ? s2t(plan.reason || "") : "";
    if (planErr && !llmWhy(llm)) planNotes.append(note(plan === null && planErr === t("prompt.why.noCards") ? "info" : "err", planErr));
    if (!plan) return;
    if (plan.mode_hint) planNotes.append(note("info", h("span", null, plan.mode_hint), d().form.mode === "multi" ? btn(t("prompt.ai.toReplace"), () => go("gen", { mode: "replace" }), { ic: "swap" }) : null));
    if (plan.lora_hint) planNotes.append(note("info", plan.lora_hint));
    for (const w of plan.warnings || []) planNotes.append(note("warn", w));
    if (plan.dropped?.length) planNotes.append(note("warn", t("prompt.ai.dropped", { list: plan.dropped.map((x) => (typeof x === "string" ? x : x.id)).join("、") })));
    if (see.open) drawFacts();
  }

  function drawFacts() {
    clear(facts);
    if (!plan) { facts.append(h("p", { class: "hint" }, planErr || t("prompt.loading"))); return; }
    facts.append(h("p", { class: "hint" }, t("prompt.ai.size", { a: plan.tokens, b: plan.room })), h("pre", { class: "pr-pre" }, plan.facts || ""),
      plan.experience ? h("pre", { class: "pr-pre" }, plan.experience) : "",
      h("ul", { class: "pr-secs" }, (plan.sections || []).map((x) => h("li", null, h("code", null, x.id), " ", x.file, h("span", { class: "hint" }, ` ${t("prompt.ai.tokens", { n: x.tokens })}`)))));
  }

  // The plan costs no model call; it is asked again when something it depends on has changed.
  const ask = debounce(async () => {
    if (dead || !box.open || store.get("online") === false) return;
    const draft = d(), { prompt, neg, ...form } = draft.form;
    const sig = JSON.stringify([form, draft.cards, draft.ai, draft.models, draft.loras, draft.recipe, draft.ai.wish.trim() ? "" : prompt]);
    if (sig === planSig) return;
    planSig = sig;
    if (form.mode !== "t2v" && !Object.keys(draft.cards).length && !(form.refmods || []).length) {   // nothing to plan with yet
      plan = null;
      planErr = t("prompt.why.noCards");
      drawProfiles();
      drawPlan();
      drawSetup();
      update();
      return;
    }
    try {
      const got = await post("/api/prompt/plan", { kind: "single", draft });
      if (planSig !== sig || dead) return;
      plan = got;
      planErr = "";
    } catch (e) {
      if (planSig !== sig || dead) return;
      plan = null;
      planErr = errText(e);
      if (e.status === 0) planSig = "";
    }
    drawProfiles();
    drawPlan();
    drawSetup();
    update();
  }, 700);

  function update() {
    if (dead) return;
    const draft = d(), { ai, form } = draft, frame = isFrame(draft), remake = plan?.profile === "swap.remake";
    if (document.activeElement !== wish && wish.value !== ai.wish) { wish.value = ai.wish; grow(); }
    counted();
    wish.placeholder = t(`prompt.ai.wishPh.${form.mode}`);
    dance.set(ai.dance);
    dance.el.hidden = frame;
    inText.set(ai.looks_in_text);
    mouth.set(ai.mouth);
    fMouth.hidden = frame || !draft.cards["video:1"];
    say.set(ai.dialogue);
    fSay.hidden = form.mode === "replace";
    lines.hidden = fSay.hidden || ai.dialogue !== "locked";
    if (!lines.hidden) drawLines(); else lineCount = -1;
    lang.set(remake ? "en" : ai.lang, remake ? t("prompt.ai.remakeEn") : "");
    tries.value = String(ai.retries);
    const noBg = Object.values(draft.cards).some((c) => c.no_bg);
    fBack.hidden = !(noBg || form.mode === "multi" || ai.background);
    const at = noBg ? aside : inside;                       // needed as soon as a picture gives no background
    if (fBack.parentNode !== at) at.append(fBack);
    if (document.activeElement !== back) back.value = ai.background;

    const reason = starting ? t("prompt.why.wait")
      : isActive(state) || state === "needs_input" ? t("prompt.why.running")
        : llmWhy(llm) || (skills?.error || (skills && !skills.ok) ? t("prompt.why.skills") : "")
          || (!ai.wish.trim() && !form.prompt.trim() && !Object.keys(draft.cards).length ? t("prompt.why.empty") : "") || planErr;
    lock(go_, reason);
    const old = (check.get(ws)?.issues || []).some((i) => i.code === "wish_changed");
    goWhy.classList.toggle("pr-old", old && !reason);
    goWhy.textContent = llmWhy(llm) ? "" : reason || (old ? t("prompt.ai.old") : "") || (!ai.wish.trim() && form.prompt.trim() ? t("prompt.ai.fromBox") : "");
    relabel(go_, t(draft.stamp ? "prompt.ai.again" : "prompt.ai.write"));
  }

  async function load(fresh = false) {
    llm = null;
    drawSetup();
    [llm, skills] = await Promise.all([llmStatus(fresh), skillStatus(fresh)]);
    if (dead) return;
    store.set("llm", llm);
    if (llm.configured === false && !d().ai.wish) box.open = false;       // nothing to do here without a language model
    drawProfiles();
    drawSetup();
    drawPlan();
    update();
  }

  offs.push(check.on(ws, update));
  offs.push(draftOf.on(ws, () => { update(); drawProfileValue(); ask(); }));
  function drawProfileValue() {
    const s = profileHost.querySelector("select");
    if (s && s.value !== d().ai.profile) drawProfiles();
  }
  offs.push(store.on("promptJobs", debounce(showJob, 100)));
  offs.push(store.on(`prompt.job.${ws}`, () => showJob()));
  offs.push(store.on("online", () => { update(); if (store.get("online")) { if (llm?.error || skills?.error) load(true); ask(); } }));
  box.addEventListener("toggle", () => { if (box.open) { grow(); ask(); } });
  drawProfiles();
  drawSetup();
  update();
  grow();
  load();
  showJob();
  ask();

  return {
    open(path) {
      box.open = true;
      const target = box.querySelector(`[data-field="${CSS.escape(path)}"]`) || box;
      if (opts.contains(target)) opts.open = true;
      (target.querySelector("textarea,input,select,button") || target).focus({ preventScroll: true });
      target.scrollIntoView({ block: "center" });
    },
    write,
    unmount() { dead = true; ask.cancel(); offs.forEach((x) => x && x()); job?.unmount(); box.remove(); },
  };
}
