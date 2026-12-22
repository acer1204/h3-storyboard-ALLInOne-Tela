// Frame of the two film pipelines: settings, questions of the server, writing, result.
import { t } from "../core/i18n.js";
import { s2t } from "../core/s2t.js";
import { get, post, del } from "../core/api.js";
import * as store from "../core/store.js";
import * as events from "../core/events.js";
import * as draft from "../core/draft.js";
import { go } from "../core/router.js";
import { toast, ask, busy } from "../core/ui.js";
import { fmtDate } from "../core/dom.js";
import { mountPromptJob, startPromptJob } from "../prompt/job.js";
import { submit } from "../gen/submit.js";
import { E, put, btn, scope, hint, errText, errorBox, errFindings, findingList, spinner, secs, clone, same, local, ensureCss } from "./util.js";
import { confirmReplace } from "./plan.js";
import { mountBlocks } from "./blocks.js";

const TONE = { queued: "mut", waiting_gpu: "mut", running: "run", needs_input: "warn", done: "ok", error: "err", canceled: "mut" };
const LIVE = ["queued", "waiting_gpu", "running", "needs_input"];
const url = (id, tail = "") => `/api/prompt/jobs/${encodeURIComponent(id)}${tail}`;

/**
 * o = {kind, ws, title, sub, steps:[ask step ids], setup(host, scope) -> {reason()}, asks:{step: mountAsk}}
 * mountAsk(el, {job, data, issues, changed()}) -> {value(), findings(list), unmount()}
 */
export function mountWizard(el, o) {
  ensureCss();
  const s = scope(), key = `film.${o.kind}`;
  let id = "", job = null, view = "", part = null, setup = null, seq = 0, partKey = "", failed = null;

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
  function reached() {
    if (!job) return 0;
    if (job.state === "needs_input" || job.state === "done") return names.indexOf(at());
    const answered = o.steps.filter((x) => Object.keys(job.steps || {}).some((k) => k.startsWith(`ask:${x}:`))).length;
    return (job.units || []).length ? names.indexOf("write") : answered;
  }

  function rows() {
    const m = store.get("promptJobs");
    return m ? [...m.values()].filter((r) => r.kind === o.kind).sort((a, b) => b.created - a.created) : [];
  }

  function select(next, show = "") {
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
    const k = now === "setup" ? "setup" : failed && !job ? "failed" : !job ? "load" : now === "result" || now === "write" ? `${now}|${id}` : `${now}|${id}|${job.ask.round}`;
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
    const far = reached(), here = names.indexOf(now);
    const sig = `${now}|${far}|${!!job}|${id}`;
    if (stepper._sig === sig) return;
    stepper._sig = sig;
    put(stepper, names.map((n, i) => {
      const open = n === "setup" ? now !== "setup" : now === "setup" && !!id && n === at();
      const inner = [E("i", { text: String(i + 1) }), E("span", { text: t(`films.step.${n}`) })];
      return E("li", { class: (n === now ? "on" : "") + (i < (now === "setup" && !job ? 0 : far) && i !== here ? " done" : ""), "aria-current": n === now ? "step" : null },
        open ? E("button", { type: "button", on: { click: () => { view = n === "setup" ? "setup" : ""; draw(); } } }, inner) : E("span", null, inner));
    }));
  }

  function drawPicker() {
    const list = rows();
    const sig = JSON.stringify([id, view, list.map((r) => [r.id, r.state, r.title])]);
    if (picker._sig === sig) return;
    picker._sig = sig;
    picker.hidden = !list.length;
    if (!list.length) return;
    const chip = (r) => E("button", { type: "button", class: "fchip" + (r.id === id && view !== "setup" ? " on" : ""), on: { click: () => select(r.id) } },
      E("span", { class: `fm-dot b-${TONE[r.state]}` }), `${r.title || t("films.wiz.untitled")} · ${t(`films.pjob.${r.state}`)}`, E("span", { class: "n", text: fmtDate(r.created) }));
    put(picker, E("span", { class: "flab", text: t("films.wiz.recent") }), list.slice(0, 6).map(chip), E("span", { class: "fsep" }),
      id && view !== "setup" ? btn(t("films.wiz.new"), () => select(""), { ic: "plus" }) : null);
  }

  // ---- step 1
  function settings(host) {
    const x = scope();
    const form = E("div"), foot = E("div", { class: "fm-bar" });
    put(host, form, foot);
    setup = o.setup(form, x);
    const why = hint("", "fm-why");
    const start = E("button", { type: "button", class: "btn fm-go", on: { click: begin } }, t("films.wiz.start"));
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
      start.disabled = !!r; start.title = r;
      put(why, r, r === t("films.why.llm") ? [" ", E("a", { href: "#/settings/service", text: t("films.wiz.to_settings") })] : null);
    }
    async function estimate() {
      put(plan, spinner(t("films.wiz.planning")));
      try {
        const p = await post("/api/prompt/plan", { kind: o.kind, draft: draft.get(o.ws) });
        put(plan, E("p", { class: "hint" }, E("b", { text: s2t(p.profile_name || p.profile || "") }), p.reason ? `：${s2t(p.reason)}` : "", ` · ${t("films.wiz.tokens", { n: p.tokens, room: p.room })}`),
          p.lora_hint ? E("p", { class: "fm-warn", text: s2t(p.lora_hint) }) : null, findingList((p.warnings || []).map((w) => (typeof w === "string" ? { text: w } : w))));
      } catch (e) { put(plan, errorBox(e)); }
    }
    async function begin() {
      const active = rows().find((r) => LIVE.includes(r.state));
      if (active && active.state !== "needs_input") {
        const a = await ask({ title: t("films.wiz.second_q"), body: t("films.wiz.second_body"), buttons: [{ id: "cancel", label: t("films.cancel"), kind: "ghost" }, { id: "yes", label: t("films.wiz.start"), kind: "primary" }] });
        if (!a) return;
      }
      await draft.flush(o.ws);
      const got = await busy(start, startPromptJob(o.kind, o.ws));
      if (got) select(got);
      drawFoot();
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
    const form = E("div"), found = E("div", { "aria-live": "polite" });
    const go_ = E("button", { type: "button", class: "btn fm-go", on: { click: send } }, t(`films.ask.${step}.ok`));
    const stop = btn(t("films.wiz.stop"), cancel, { kind: "ghost", ic: "stop" });
    put(host, E("section", { class: "panel fm-ask" }, E("h3", { text: t(`films.ask.${step}.title`) }), E("p", { class: "ph", text: t(`films.ask.${step}.text`) }), round ? E("p", { class: "fm-warn", text: t("films.ask.again") }) : null,
      findingList(job.ask.data.issues)), form, E("div", { class: "fm-bar" }, go_, stop, found));
    let timer = 0;
    const ctl = o.asks[step](form, { job, data: clone(data), changed: () => { clearTimeout(timer); timer = setTimeout(() => local.set(memo, { of: job.rev, data: ctl.value() }), 600); } });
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

  // ---- writing
  function writing(host) {
    const box = E("div", { class: "fm-stage" }), extra = E("div", { class: "row fm-after" });
    put(host, box, extra);
    const pj = mountPromptJob(box, { id, apply: false });
    function update(j) {
      const over = j.state === "error" || j.state === "canceled";
      put(extra, over ? btn(t("films.wiz.remove"), remove, { ic: "trash" }) : null, over ? btn(t("films.wiz.back_setup"), () => { view = "setup"; draw(); }, { ic: "pen" }) : null);
    }
    update(job);
    return { update, unmount: () => pj && pj.unmount() };
  }

  async function remove() {
    const a = await ask({ title: t("films.wiz.remove_q"), body: t("films.wiz.remove_body"), buttons: [{ id: "cancel", label: t("films.cancel"), kind: "ghost" }, { id: "yes", label: t("films.wiz.remove"), kind: "danger" }] });
    if (!a) return;
    try { await del(url(id)); select(""); } catch (e) { toast(errText(e), { kind: "error" }); }
  }

  // ---- result
  function result(host) {
    const top = E("section", { class: "panel" }), units = E("div"), list = E("section", { class: "panel" });
    put(host, top, list, units);
    const pj = mountPromptJob(units, { id, apply: false });
    let blocks = null, sig = "";
    async function apply(run, b) {
      if (!(await confirmReplace())) return;
      try {
        await draft.flush("md");
        await busy(b, draft.apply("md", { prompt_job: id }));
        if (run) { await busy(b, submit("md", { title: job.input.draft.title })); go("md"); } else { toast(t("films.wiz.applied"), { kind: "ok" }); go("md"); }
      } catch (e) {
        const n = e.details && e.details.units;
        toast(errText(e) + (n && n.length ? ` (${t("films.wiz.units", { list: n.map((u) => (u && u.n) || u).join("、") })})` : ""), { kind: "error" });
      }
    }
    function update(j) {
      const now = JSON.stringify([j.rev]);
      if (now === sig) return;
      sig = now;
      const fails = j.units.filter((u) => u.state === "fail"), skip = j.units.filter((u) => u.state === "skip").length, plan = j.result && j.result.plan;
      const off = fails.length ? t("films.wiz.fail_why", { list: fails.map((u) => u.n).join("、") }) : "";
      const use = btn(t("films.wiz.use"), (ev) => apply(false, ev.currentTarget), { kind: "", disabled: !!off, title: off }), make = btn(t("films.wiz.use_run"), (ev) => apply(true, ev.currentTarget), { kind: "ghost", disabled: !!off, title: off });
      put(top, E("h3", { text: t("films.wiz.ready") }), E("p", { class: "ph", text: plan ? t("films.wiz.ready_text", { n: plan.doc.blocks.length, len: secs(plan.seconds) }) + (skip ? " " + t("films.wiz.skipped", { n: skip }) : "") : "" }),
        (j.warnings || []).length ? findingList(j.warnings.map((w) => ({ text: s2t(typeof w === "string" ? w : w.text) }))) : null,
        off ? E("p", { class: "fm-bad", text: off }) : null, E("div", { class: "row" }, use, make, btn(t("films.wiz.remove"), remove, { ic: "trash" })));
      list.hidden = !plan;
      if (plan) { const opt = { plan, cards: j.input.draft.cards || {} }; if (blocks) blocks.update(opt); else { const h = E("div"); put(list, E("h3", { text: t("films.blocks.title") }), h); blocks = mountBlocks(h, opt); } }
    }
    update(job);
    return { update, unmount() { pj && pj.unmount(); blocks && blocks.unmount(); } };
  }

  // ---- life
  s.add(store.on("promptJobs", () => {
    drawPicker();
    const r = id && (store.get("promptJobs") || new Map()).get(id);
    if (r && (!job || r.rev !== job.rev)) load();
  }));
  s.add(events.onReset(() => { if (id) load(); }));
  s.add(events.on("prompt_gone", (d) => { if (d.id === id) select(""); }));
  s.listen(window, "h3:submit", () => { const b = page.querySelector(".fm-go"); if (b && !b.disabled) b.click(); });
  s.listen(window, "h3:focus", (ev) => { if (ev.detail && ev.detail.ws === o.ws && partKey !== "setup") { view = "setup"; draw(); } });

  const live = rows().find((r) => LIVE.includes(r.state)), before = local.get(key);
  select(before === null || before === undefined ? (live ? live.id : "") : before || (live ? live.id : ""));
  return { unmount() { if (part && part.unmount) part.unmount(); s.end(); seq++; el.replaceChildren(); } };
}

