// Frame of the two film pipelines: settings, questions of the server, writing, result.
import { t } from "../core/i18n.js";
import { s2t } from "../core/s2t.js";
import { get, post, del } from "../core/api.js";
import * as store from "../core/store.js";
import * as events from "../core/events.js";
import * as draft from "../core/draft.js";
import { go } from "../core/router.js";
import { toast, ask, busy, sheet } from "../core/ui.js";
import { fmtDate, uid } from "../core/dom.js";
import { mountPromptJob } from "../prompt/job.js";
import { submit } from "../gen/submit.js";
import { mountStage } from "../gen/stage.js";
import { E, put, btn, scope, hint, errText, errorBox, errFindings, findingList, spinner, secs, clone, same, local, ensureCss } from "./util.js";
import { confirmReplace } from "./plan.js";
import { mountBlocks } from "./blocks.js";
import { mountJobLine } from "./run.js";
import { followJob, filmOf, loadFilms, isActive } from "./states.js";

const TONE = { queued: "mut", waiting_gpu: "mut", running: "run", needs_input: "warn", done: "ok", error: "err", canceled: "mut" };
const LIVE = ["queued", "waiting_gpu", "running", "needs_input"];
const url = (id, tail = "") => `/api/prompt/jobs/${encodeURIComponent(id)}${tail}`;

/**
 * o = {kind, ws, title, sub, steps:[ask step ids], setup(host, scope) -> {reason()}, asks:{step: mountAsk}, fill(draft copy) adds what the user left open}
 * mountAsk(el, {job, data, issues, changed(), morePictures()}) -> {value(), findings(list), zh(), unmount()}
 */
export function mountWizard(el, o) {
  ensureCss();
  const s = scope(), key = `film.${o.kind}`;
  let id = "", job = null, view = "", part = null, setup = null, seq = 0, partKey = "", failed = null, redo = "";
  const keys = new Map();                       // finished prompt job -> {rev, key} of its storyboard, to find the film made of it

  const stepper = E("ol", { class: "fm-steps" });
  const picker = E("div", { class: "row fm-jobs" });
  const page = E("div");
  el.append(E("div", { class: "fm-view fm-wizard" }, E("header", null, E("h1", { class: "vh", text: o.title }), E("p", { class: "vs", text: o.sub })), stepper, picker, page));

  const names = ["setup", ...o.steps, "write", "result"];
  /** The step the job itself stands at. */
  function at() {
    if (!job) return "setup";
    if (job.state === "needs_input" && job.ask) return job.ask.step;
    if (job.state === "done") return "result";
    return "write";
  }
  /** The same for the step line: while the AI still prepares a question, that question is the current step. */
  function standing() {
    if (!job || job.state === "needs_input" || job.state === "done" || (job.units || []).length) return at();
    return names[1 + o.steps.filter((x) => Object.keys(job.steps || {}).some((k) => k.startsWith(`ask:${x}:`))).length];
  }

  function rows() {
    const m = store.get("promptJobs");
    return m ? [...m.values()].filter((r) => r.kind === o.kind).sort((a, b) => b.created - a.created) : [];
  }

  function select(next, show = "") {
    redo = "";
    if (id !== next) { id = next; job = null; failed = null; seq++; partKey = ""; local.set(key, id); }
    view = show;
    if (id) load();
    draw();
  }

  async function load() {
    const mine = ++seq, want = id;
    try {
      const got = await get(url(want) + (job ? `?since=${job.rev}` : ""));
      if (mine !== seq || want !== id) return;
      failed = null;
      if (!got.unchanged) job = got;
    } catch (e) {
      if (mine !== seq || want !== id) return;
      if (e.code === "not_found") { id = ""; job = null; local.del(key); } else failed = e;
    }
    draw();
  }

  function draw() {
    const now = view === "setup" || !id ? "setup" : at();
    drawSteps(now);
    drawPicker();
    const k = now === "setup" ? `setup|${id}` : failed && !job ? "failed" : !job ? "load" : now === "result" || now === "write" ? `${now}|${id}` : `${now}|${id}|${job.ask.round}`;
    if (k === partKey) { if (part && part.update) part.update(job); return; }
    partKey = k;
    if (part && part.unmount) part.unmount();
    part = null; setup = null;
    const host = E("div");
    put(page, host);
    if (now === "setup") part = settings(host);
    else if (k === "failed") put(host, errorBox(failed, load));
    else if (k === "load") put(host, spinner());
    else if (now === "write") part = writing(host);
    else if (now === "result") part = result(host);
    else part = question(host, now);
  }

  function drawSteps(now) {
    const step = standing(), far = names.indexOf(step), here = now === "setup" ? 0 : far;
    const works = !!job && o.steps.includes(step) && job.state !== "needs_input";      // nothing to confirm yet
    const sig = `${now}|${far}|${!!job}|${id}|${works}`;
    if (stepper._sig === sig) return;
    stepper._sig = sig;
    put(stepper, names.map((n, i) => {
      const open = n === "setup" ? now !== "setup" : now === "setup" && !!id && n === step;
      const inner = [E("i", { text: String(i + 1) }), E("span", { text: t(works && n === step ? `films.work.${n}` : `films.step.${n}`) })];
      return E("li", { class: (i === here ? "on" : "") + (i < far && i !== here ? " done" : ""), "aria-current": i === here ? "step" : null },
        open ? E("button", { type: "button", on: { click: () => { view = n === "setup" ? "setup" : ""; draw(); } } }, inner) : E("span", null, inner));
    }));
  }

  /** State of a chip: a finished prompt job goes on with the film that was made of it. */
  function chipState(r) {
    const film = r.state === "done" && filmOf((keys.get(r.id) || {}).key);
    if (!film) return { text: t(`films.pjob.${r.state}`), tone: r.state === "done" ? "mut" : TONE[r.state] };
    const k = isActive(film) ? "run" : ["done", "reused"].includes(film.state) ? "ok" : "err";
    return { text: t(`films.pfilm.${k}`), tone: k };
  }
  async function findKey(r) {
    if (r.state !== "done" || (keys.get(r.id) || {}).rev === r.rev) return;
    keys.set(r.id, { rev: r.rev, key: "" });
    try {
      const got = r.id === id && job && job.rev === r.rev ? job : await get(url(r.id));
      keys.set(r.id, { rev: r.rev, key: (got.result && got.result.plan && got.result.plan.md_key) || "" });
      drawPicker();
    } catch { keys.delete(r.id); }
  }

  function drawPicker() {
    const list = rows();
    list.slice(0, 6).forEach(findKey);
    const sig = JSON.stringify([id, view, list.map((r) => [r.id, r.title, chipState(r)])]);
    if (picker._sig === sig) return;
    picker._sig = sig;
    picker.hidden = !list.length;
    if (!list.length) return;
    const chip = (r) => {
      const st = chipState(r);
      return E("button", { type: "button", class: "fchip" + (r.id === id && view !== "setup" ? " on" : ""), title: r.title, on: { click: () => select(r.id) } },
        E("span", { class: `fm-dot b-${st.tone}` }), E("span", { class: "fm-jobname", text: r.title.replace(/[，。！？、…]+$/, "") || t("films.wiz.untitled") }), `· ${st.text}`, E("span", { class: "n", text: fmtDate(r.created) }));
    };
    put(picker, E("span", { class: "flab", text: t("films.wiz.recent") }), list.slice(0, 6).map(chip), E("span", { class: "fsep" }),
      id && view !== "setup" ? btn(t("films.wiz.new"), () => select(""), { ic: "plus" }) : null);
  }

  // ---- step 1
  function settings(host) {
    const x = scope();
    const form = E("div"), foot = E("div", { class: "fm-bar" });
    put(host, id ? E("div", { class: "row fm-oldjob" }, hint(t(redo === id ? "films.wiz.setup_redo" : "films.wiz.setup_old")), btn(t("films.wiz.to_job"), () => select(id), { ic: "back" })) : null, form, foot);
    setup = o.setup(form, x);
    const why = hint("", "fm-why");
    const start = E("button", { type: "button", class: "btn fm-go", on: { click: begin } }, t(`films.start.${o.kind}`));
    const plan = E("div", { class: "fm-plan", "aria-live": "polite" });
    const look = btn(t("films.wiz.plan"), () => busy(look, estimate()), { kind: "ghost" });
    put(foot, start, look, why, plan);
    function reason() {
      if (store.get("online") === false) return t("films.why.server");
      const st = store.get("status");
      if (st && st.llm && !st.llm.configured) return t("films.why.llm");
      return setup.reason();
    }
    function drawFoot() {
      const r = reason();
      start.disabled = !!r; start.title = r; look.hidden = !!r;
      put(why, r, r === t("films.why.llm") ? [" ", E("a", { href: "#/settings/service", text: t("films.wiz.to_settings") })] : null);
    }
    /** Written into the copy only: opening the page must not change the draft, another device may have it open too. */
    const ready = () => { const d = clone(draft.get(o.ws)); o.fill(d); return d; };
    async function estimate() {
      put(plan, spinner(t("films.wiz.planning")));
      try {
        const p = await post("/api/prompt/plan", { kind: o.kind, draft: ready() });
        put(plan, E("p", { class: "hint" }, E("b", { text: s2t(p.profile_name || p.profile || "") }), p.reason ? `：${s2t(p.reason)}` : "", p.room ? ` · ${t("films.wiz.length", { p: Math.max(1, Math.round((p.tokens / p.room) * 100)) })}` : ""),
          p.lora_hint ? E("p", { class: "fm-warn", text: s2t(p.lora_hint) }) : null, findingList((p.warnings || []).map((w) => (typeof w === "string" ? { text: w } : w))));
      } catch (e) { put(plan, errorBox(e)); }
    }
    async function begin() {
      const active = rows().find((r) => LIVE.includes(r.state));
      if (active && active.state !== "needs_input") {
        const a = await ask({ title: t("films.wiz.second_q"), body: t("films.wiz.second_body"), buttons: [{ id: "cancel", label: t("films.cancel"), kind: "ghost" }, { id: "yes", label: t("films.wiz.queue"), kind: "primary" }] });
        if (!a) return;
      }
      await draft.flush(o.ws);
      const old = redo === id ? id : "", got = await busy(start, create());
      if (got) {
        if (old) post(url(old, "/cancel"), {}).catch(() => { /* it has ended meanwhile */ });
        select(got);
      }
      drawFoot();
    }
    async function create() {
      try {
        const { id: next } = await post("/api/prompt/jobs", { kind: o.kind, draft: ready(), card: null, idem: uid() });
        events.poke();
        return next;
      } catch (e) {
        const setting = e.code === "llm_unset" || e.code === "skills_missing";
        toast(errText(e), { kind: "error", action: setting ? { label: t("films.wiz.to_settings"), run: () => go("settings", { sub: "service" }) } : undefined });
        return "";
      }
    }
    x.add(draft.on(o.ws, drawFoot));
    for (const k of ["online", "status"]) x.add(store.on(k, drawFoot));
    drawFoot();
    return { unmount: () => x.end() };
  }

  // ---- questions
  function question(host, step) {
    const round = job.ask.round, memo = `ask.${id}.${step}.${round}`, kept = local.get(memo);
    const data = kept && same(kept.of, job.rev) ? kept.data : job.ask.data;
    const form = E("div"), found = E("div", { "aria-live": "polite" }), why = hint("", "fm-why");
    const go_ = E("button", { type: "button", class: "btn fm-go", on: { click: send } });
    const stop = btn(t("films.wiz.stop"), cancel, { kind: "ghost", ic: "stop" });
    const zhBox = E("div", { class: "row fm-zhrow", hidden: true });
    put(host, E("section", { class: "panel fm-ask" }, E("h3", { text: t(`films.ask.${step}.title`) }), E("p", { class: "ph", text: t(`films.ask.${step}.text`) }), zhBox, round ? E("p", { class: "fm-warn", text: t("films.ask.again") }) : null,
      findingList(job.ask.data.issues)), form, E("div", { class: "fm-bar" }, go_, stop, why, found));
    let timer = 0;
    const ctl = o.asks[step](form, { job, data: clone(data), morePictures, changed: () => { drawGo(); clearTimeout(timer); timer = setTimeout(() => local.set(memo, { of: job.rev, data: ctl.value() }), 600); } });
    if (ctl.zh) {
      zhBox.hidden = false;
      put(zhBox, hint(t("films.ask.hans")), btn(t("films.ask.zh"), () => sheet({ title: t("films.ask.zh"), wide: true, body: E("div", { class: "fm-stack" }, ctl.zh().map((x) => E("div", null, E("b", { text: s2t(x.title) }), x.lines.filter(Boolean).map((line) => E("p", { class: "fm-long", text: s2t(line) }))))) }), { ic: "eye" }));
    }
    /** ctl.reason() says what is still open, ctl.label() what the button does now. */
    function drawGo() {
      const r = ctl.reason ? ctl.reason() : "";
      go_.textContent = (ctl.label && ctl.label()) || t(`films.ask.${step}.ok`);
      go_.disabled = !!r; go_.title = r;
      if (why.textContent !== r) why.textContent = r;
    }
    drawGo();
    async function send() {
      put(found);
      ctl.findings && ctl.findings([]);
      try {
        await busy(go_, post(url(id, "/answer"), { step, base_rev: job.rev, data: ctl.value() }));
        clearTimeout(timer); local.del(memo);
        load();
      } catch (e) {
        if (e.code === "conflict") { toast(t("films.ask.conflict"), { kind: "warn" }); partKey = ""; return load(); }
        const list = errFindings(e);
        ctl.findings && ctl.findings(list);
        put(found, list.length ? findingList(list.map((x) => ({ level: "block", ...x }))) : errorBox(e));
        found.scrollIntoView({ block: "nearest" });
      }
    }
    async function cancel() {
      const a = await ask({ title: t("films.wiz.stop_q"), body: t("films.wiz.stop_body"), buttons: [{ id: "cancel", label: t("films.wiz.keep_on"), kind: "ghost" }, { id: "yes", label: t("films.wiz.stop"), kind: "danger" }] });
      if (!a) return;
      try { await busy(stop, post(url(id, "/cancel"), {})); load(); } catch (e) { toast(errText(e), { kind: "error" }); }
    }
    return { unmount() { clearTimeout(timer); ctl.unmount && ctl.unmount(); } };
  }

  /** The pictures of a job are fixed when it starts, so one more needs a new analysis. The old job stays until that one starts. */
  async function morePictures() {
    const a = await ask({ title: t("films.ask.more_q"), body: t("films.ask.more_body"), buttons: [{ id: "cancel", label: t("films.cancel"), kind: "ghost" }, { id: "yes", label: t("films.ask.more_yes"), kind: "primary" }] });
    if (!a) return;
    redo = id; view = "setup"; draw();
    const box = page.querySelector(".fm-newpeople");
    if (box) box.scrollIntoView({ block: "center" });
  }

  // ---- writing
  function writing(host) {
    const box = E("div", { class: "fm-stage" }), extra = E("div", { class: "row fm-after" });
    put(host, box, extra);
    const pj = mountPromptJob(box, { id, apply: false });
    function update(j) {
      const over = j.state === "error" || j.state === "canceled", asks = names.indexOf(standing()) < names.indexOf("write");
      put(extra, over ? btn(t("films.wiz.remove"), remove, { ic: "trash" }) : hint(t(asks ? "films.wiz.then_ask" : "films.wiz.then_film")), over ? btn(t("films.wiz.back_setup"), () => { view = "setup"; draw(); }, { ic: "pen" }) : null);
    }
    update(job);
    return { update, unmount: () => pj && pj.unmount() };
  }

  async function remove() {
    const a = await ask({ title: t("films.wiz.remove_q"), body: t("films.wiz.remove_body"), buttons: [{ id: "cancel", label: t("films.cancel"), kind: "ghost" }, { id: "yes", label: t("films.wiz.remove"), kind: "danger" }] });
    if (!a) return;
    try { await del(url(id)); select(""); } catch (e) { toast(errText(e), { kind: "error" }); }
  }

  // ---- result: the film itself is made and shown here too, so nobody has to look for it on another page
  function result(host) {
    const top = E("section", { class: "panel" }), line = E("div", { hidden: true }), stageBox = E("div", { class: "fm-stage", hidden: true });
    const units = E("div"), prompts = E("details", { class: "fm-fold fm-prompts", open: true }, E("summary", { text: t("films.wiz.prompts") }), units), list = E("details", { class: "panel fm-fold fm-gap" });
    put(host, top, line, stageBox, prompts, list);
    const pj = mountPromptJob(units, { id, apply: false }), jobLine = mountJobLine(line, { ws: "md", mine: () => draft.get("md").stamp?.job === id });
    let blocks = null, sig = "", film = null, stage = null, staged = "", sending = false;
    const follow = followJob("md", (row) => {
      if (row && !film) prompts.open = false;
      film = row; jobLine.set(row);
      const next = row ? row.id : "";
      if (next !== staged) {
        staged = next;
        if (stage) stage.unmount();
        stage = next ? mountStage(put(stageBox), { ws: "md", jobId: next }) : null;
        stageBox.hidden = !next;
      }
      update(job);
    });
    async function apply(run, b) {
      if (!(await confirmReplace())) return;
      try {
        await draft.flush("md");
        await busy(b, draft.apply("md", { prompt_job: id }));
        if (run) await send(b); else { go("md"); toast(t("films.wiz.applied"), { kind: "ok" }); }
      } catch (e) {
        const n = e.details && e.details.units;
        toast(errText(e) + (n && n.length ? ` (${t("films.blocks.nth", { list: n.map((u) => (u && u.n) || u).join("、") })})` : ""), { kind: "error" });
      }
    }
    async function send(b) {
      if (sending) return;
      sending = true;
      try { await draft.flush("md"); await busy(b, submit("md", { title: job.input.draft.title })); } finally { sending = false; }
    }
    /** Would 生成 on the md page make something else than this job? */
    const changed = (md) => md.form.md.text !== (job.result || {}).md_text || Object.keys(md.form.md.edits || {}).length > 0 || !!md.film.picks || md.form.md.render === "whole" || md.film.join === "none";
    /** What the page says and offers now: [title, text, buttons]. */
    function stand(inMd, off, plan, skip) {
      const act = (key, run, main) => btn(t(key), (ev) => run(ev.currentTarget), { kind: main ? "" : "ghost" });
      const remake = act("films.wiz.redo", (b) => (inMd ? go("md") : apply(false, b)));
      const n = film ? (film.done_blocks || []).length : 0;
      if (film && isActive(film)) return [t("films.wiz.film_run", { n, total: film.blocks }), t("films.wiz.film_run_text"), []];
      if (film && film.state === "done") return film.film_state === "error" ? [t("films.wiz.film_unjoined"), t("films.wiz.film_unjoined_text"), [remake]] : [t("films.wiz.film_done"), t("films.wiz.film_done_text"), [remake]];
      if (film) return [t("films.wiz.film_stop", { n, total: film.blocks }), t("films.wiz.film_stop_text"), [remake]];
      const text = plan ? t("films.wiz.ready_text", { n: plan.doc.blocks.length, len: secs(plan.seconds) }) + [["films.wiz.kept", plan.doc.blocks.filter((b) => b.passthrough).length], ["films.wiz.skipped", o.kind === "story_film" ? skip : 0]].map(([k, x]) => (x ? t(k, { n: x }) : "")).join("") : "";
      if (off) return [t("films.wiz.not_ready"), "", []];
      if (inMd && changed(draft.get("md"))) return [t("films.wiz.in_md_changed"), t("films.wiz.in_md_changed_text"), [act("films.wiz.use_here", (b) => apply(true, b), true), act("films.wiz.open_md", () => go("md"))]];
      if (inMd) return [t("films.wiz.in_md"), text, [act("films.wiz.use_run", send, true), act("films.wiz.open_md", () => go("md"))]];
      return [t("films.wiz.ready"), text, [act("films.wiz.use_run", (b) => apply(true, b), true), act("films.wiz.use", (b) => apply(false, b))]];
    }
    function update(j) {
      const md = draft.get("md"), inMd = (md.stamp || {}).job === id, plan = j.result && j.result.plan;
      follow.key(plan ? plan.md_key : "");
      const now = JSON.stringify([j.rev, inMd, inMd && changed(md), film && [film.id, film.state, film.blocks, film.film_state, (film.done_blocks || []).length]]);
      if (now === sig) return;
      sig = now;
      const fails = j.units.filter((u) => u.state === "fail"), skip = j.units.filter((u) => u.state === "skip").length;
      const off = fails.length && !film ? t("films.wiz.fail_why", { list: fails.map((u) => t("films.block_n", { n: u.n }) + (u.title ? `（${s2t(u.title)}）` : "")).join("、") }) : "";
      if (off) prompts.open = true;
      const [title, text, acts] = stand(inMd, off, plan, skip);
      put(top, E("h3", { text: title }), text ? E("p", { class: "ph", text }) : null,
        !film && (j.warnings || []).length ? findingList(j.warnings.map((w) => ({ text: s2t(typeof w === "string" ? w : w.text) }))) : null,
        off ? E("p", { class: "fm-bad", text: off }) : null, film && isActive(film) ? null : E("div", { class: "row" + (off ? " fm-gap" : "") }, acts, btn(t("films.wiz.remove"), remove, { ic: "trash" })));
      list.hidden = !plan;
      if (plan) { const opt = { plan, cards: j.input.draft.cards || {} }; if (blocks) blocks.update(opt); else { const h = E("div"); put(list, E("summary", { text: t("films.wiz.overview") }), h); blocks = mountBlocks(h, opt); } }
    }
    update(job);
    const offMd = draft.on("md", () => update(job));
    return { update, unmount() { offMd(); follow.end(); jobLine.unmount(); stage && stage.unmount(); pj && pj.unmount(); blocks && blocks.unmount(); } };
  }

  // ---- life
  s.add(store.on("promptJobs", () => {
    drawPicker();
    const r = id && (store.get("promptJobs") || new Map()).get(id);
    if (r && (!job || r.rev !== job.rev)) load();
  }));
  s.add(store.on("jobs", drawPicker));
  loadFilms().then(drawPicker);
  s.add(events.onReset(() => { if (id) load(); }));
  s.add(events.on("prompt_gone", (d) => { if (d.id === id) select(""); }));
  s.listen(window, "h3:submit", () => { const b = page.querySelector(".fm-go"); if (b && !b.disabled) b.click(); });
  s.listen(window, "h3:focus", (ev) => { if (ev.detail && ev.detail.ws === o.ws && !partKey.startsWith("setup")) { view = "setup"; draw(); } });

  const live = rows().find((r) => LIVE.includes(r.state)), before = local.get(key);
  select(before === null || before === undefined ? (live ? live.id : "") : before || (live ? live.id : ""));
  return { unmount() { if (part && part.unmount) part.unmount(); s.end(); seq++; el.replaceChildren(); } };
}

