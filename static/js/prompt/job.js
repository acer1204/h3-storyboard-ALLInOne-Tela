// One prompt job: progress, units with findings, edit, rewrite, apply. Also starts jobs.
import { h, clear, keyed, debounce, fmtDur, uid } from "../core/dom.js";
import { t, has } from "../core/i18n.js";
import { s2t } from "../core/s2t.js";
import { get, post, put, thumbUrl } from "../core/api.js";
import * as store from "../core/store.js";
import * as events from "../core/events.js";
import * as draftOf from "../core/draft.js";
import * as check from "../core/check.js";
import { go } from "../core/router.js";
import { ask, toast, copy, busy } from "../core/ui.js";
import { mountEditor } from "./editor.js";
import { hasSections } from "./syntax.js";
import { btn, lock, relabel, note, isFrame, errText, withOwnSound } from "./bits.js";

const ACTIVE = ["queued", "waiting_gpu", "running"];
export const isActive = (state) => ACTIVE.includes(state);
export const isOver = (state) => ["done", "error", "canceled"].includes(state);
const BADGE = { queued: "b-mut", waiting_gpu: "b-mut", running: "b-run", needs_input: "b-warn", done: "b-ok", error: "b-err", canceled: "b-mut" };
const UNIT_BADGE = { todo: "b-mut", writing: "b-run", ok: "b-ok", warn: "b-warn", fail: "b-err", stale: "b-warn", skip: "b-mut" };
const WISH_MAX = 4000;
const path = (id, tail = "") => `/api/prompt/jobs/${encodeURIComponent(id)}${tail}`;

/** The prompt in the box describes pictures that were replaced: only the sentence it was written for still counts. */
async function swappedWish(ws, draft) {
  if (!draft.stamp?.job || !hasSections(draft.form.prompt) || !(check.get(ws)?.issues || []).some((i) => i.code === "cards_changed")) return null;
  try {
    const wish = (await get(path(draft.stamp.job))).input.draft.ai.wish;
    return hasSections(wish) ? "" : wish;
  } catch { return ""; }
}

/** Creates a job from the draft of ws. Resolves to the id, "" when the server refused (a toast says why). */
export async function startPromptJob(kind, ws, { card = null } = {}) {
  const draft = JSON.parse(JSON.stringify(draftOf.get(ws)));
  // Without a wish the text of the prompt box is the wish: a plain sentence, or a prompt to divide into parts.
  if (kind === "single" && !draft.ai.wish.trim()) {
    draft.ai.wish = (await swappedWish(ws, draft)) ?? (draft.form.prompt || "").slice(0, WISH_MAX);
  }
  try {
    const { id } = await post("/api/prompt/jobs", { kind, draft, card, idem: uid() });
    if (kind === "single") store.set(`prompt.job.${ws}`, id);
    events.poke();
    return id;
  } catch (e) {
    const setup = e.code === "llm_unset" || e.code === "skills_missing";
    toast(errText(e), { kind: "error", action: setup ? { label: t("prompt.toSettings"), run: () => go("settings", { sub: "service" }) } : undefined });
    return "";
  }
}

export async function cancelJob(id) {
  try { await post(path(id, "/cancel"), {}); events.poke(); } catch (e) { if (e.code !== "wrong_state") toast(errText(e), { kind: "error" }); }
}

/** Calls fn(job) with every new revision. fn(null, error) when it cannot be read. */
function watchJob(id, fn) {
  let rev = -1, job = null, pulling = false, again = false, off = false;
  async function pull() {
    if (off) return;
    if (pulling) { again = true; return; }
    pulling = true;
    try {
      const got = await get(`${path(id)}${rev >= 0 ? `?since=${rev}` : ""}`);
      if (!off && !got.unchanged) { job = got; rev = got.rev; fn(job); }
    } catch (e) {
      if (!off && (e.code === "not_found" || !job)) fn(null, e);
      if (e.code === "not_found") stop();
    }
    pulling = false;
    if (again) { again = false; setTimeout(pull, 250); }
  }
  const offs = [
    events.on("prompt_job", (row) => { if (row.id === id && row.rev !== rev) pull(); }),
    events.on("prompt_gone", (d) => { if (d.id === id) { fn(null, { code: "not_found", message: t("prompt.job.gone") }); stop(); } }),
  ];
  // The event feed is the normal way; this catches an event that was lost.
  const timer = setInterval(() => { if (!document.hidden && (!job || isActive(job.state))) pull(); }, 6000);
  function stop() { off = true; clearInterval(timer); offs.forEach((x) => x && x()); }
  pull();
  return { stop, pull };
}

/** Resolves with the whole job when it is over. */
export function waitJob(id, onChange = () => {}) {
  return new Promise((ok, no) => {
    const w = watchJob(id, (job, err) => {
      if (err) { w.stop(); no(err); return; }
      onChange(job);
      if (isOver(job.state) || job.state === "needs_input") { queueMicrotask(() => w.stop()); ok(job); }
    });
  });
}

// ---- what a patch changes ----
function flat(obj, base = "", out = {}) {
  for (const [k, v] of Object.entries(obj || {})) {
    if (v && typeof v === "object" && !Array.isArray(v)) flat(v, `${base}${k}.`, out); else out[base + k] = v;
  }
  return out;
}
const dig = (obj, p) => p.split(".").reduce((o, k) => (o === null || o === undefined ? undefined : o[k]), obj);
function show(p, v) {
  if (v === "" || v === null || v === undefined) return t("prompt.v.none");
  if (typeof v === "boolean") return t(v ? "prompt.v.on" : "prompt.v.off");
  if (Array.isArray(v)) return p.endsWith("trim") && !v[0] && !v[1] ? t("prompt.v.whole") : v.map((x) => (typeof x === "object" ? x?.lora || "" : x)).join("–");
  const key = `prompt.v.${p}.${v}`;
  return has(key) ? t(key) : s2t(String(v)).slice(0, 40);
}
/** [{path, label, from, to}] without the prompt itself. */
export function patchChanges(draft, patch) {
  const out = [];
  const add = (p, from, to) => {
    if (JSON.stringify(from) !== JSON.stringify(to)) out.push({ path: p, label: has(`prompt.f.${p}`) ? t(`prompt.f.${p}`) : p, from: show(p, from), to: show(p, to) });
  };
  for (const [p, v] of Object.entries(flat(patch.form))) if (!["prompt", "auto_fill", "fill_lang"].includes(p) && !p.startsWith("looks")) add(p, dig(draft.form, p), v);
  for (const [key, change] of Object.entries(patch.cards || {})) {
    if (change?.trim) add("trim", draft.cards[key]?.trim || [0, 0], change.trim);
  }
  for (const [p, v] of Object.entries(patch.models || {})) add(p, draft.models[p], v);
  return out;
}

/**
 * mountPromptJob(el, {id, apply, auto, onApply, onClose, onState})
 * apply: show 套用 (default for `single`). Film pipelines show their own confirm pages for `ask`.
 * auto(): true when the finished text may go into the prompt box without a click;
 * asked again until the text is in or decided about. onRedo(): the text of this job is written again or was changed here.
 * onSame(): the box holds the finished text; onAnswer(): a question of the job was answered.
 * fillIn(): applies the text; before(): the text it replaced or ""; putBack(): puts that one into the box again.
 */
export function mountPromptJob(el, { id, apply = null, auto = null, fillIn = null, before = null, putBack = null, onRedo, onSame, onAnswer, onApply, onClose, onState } = {}) {
  let job = null, patch = null, patchRev = -1, patchOf = -1, gone = false, zh = false, done = null, using = false, refused = -1;
  const bodies = new Map();                 // unit number -> controls of its open body
  const opened = new Map();                 // unit number -> open by the user (true, false)

  const badge = h("span", { class: "badge b-mut" });
  const step = h("span", { class: "pr-step" });
  const time = h("span", { class: "hint pr-num" });
  const stopB = btn(t("prompt.job.cancel"), (e, b) => busy(b, cancelJob(id)), { ic: "stop" });
  const goOn = btn(t("prompt.job.resume"), (e, b) => busy(b, call("/resume", {})), { ic: "refresh" });
  const zhB = btn(t("prompt.zh.show"), () => { zh = !zh; draw(); }, { ic: "eye" });
  zhB.setAttribute("aria-pressed", "false");
  const closeB = h("button", { type: "button", class: "btn ghost mini", title: t("prompt.close"), "aria-label": t("prompt.close"), onclick: () => onClose?.() }, "×");
  const fill = h("i"), bar = h("div", { class: "bar", role: "progressbar", "aria-label": t("prompt.job.progress"), "aria-valuemin": "0", "aria-valuemax": "100" }, fill);
  const notes = h("div", { "aria-live": "polite" });
  const asks = h("div");
  const units = h("div", { class: "pr-units" });
  const foot = h("div");
  const info = h("div", { class: "pr-info" });
  const more = h("details", { class: "pr-more" }, h("summary", null, t("prompt.job.details")), info);
  const box = h("div", { class: "pr-job", "data-job": id },
    h("div", { class: "row pr-job-head" }, badge, step, time, h("span", { class: "pr-grow" }), zhB, stopB, goOn, onClose ? closeB : null),
    bar, notes, asks, foot, units, more);
  el.append(box);

  const applyOn = () => (apply === null ? job.kind === "single" : apply);
  const wsOf = () => job.input.draft.ws;

  async function call(tail, body) {
    try { const row = await post(path(id, tail), body); events.poke(); watch.pull(); return row; }
    catch (e) { toast(errText(e), { kind: "error" }); return null; }
  }

  // ---- whole job ----
  function draw() {
    if (gone || !job) return;
    const s = job.state;
    badge.className = `badge ${BADGE[s] || "b-mut"}`;
    badge.textContent = t(`prompt.state.${s}`);
    const count = job.total > 1 ? ` ${Math.min(job.done, job.total)}/${job.total}` : "";
    step.textContent = isActive(s) && s !== "queued" ? `${s2t(job.step_label || "")}${count}` : "";
    tick();
    stopB.hidden = !(isActive(s) || s === "needs_input");
    goOn.hidden = !(s === "error" || s === "canceled");
    closeB.disabled = isActive(s);
    zhB.hidden = inBox() || !job.units.some((u) => u.prompt);
    zhB.setAttribute("aria-pressed", String(zh));
    relabel(zhB, t(zh ? "prompt.zh.hide" : "prompt.zh.show"));
    bar.hidden = !isActive(s);
    const p = job.total ? Math.round((Math.min(job.done, job.total) / job.total) * 100) : 0;
    fill.style.width = `${Math.max(p, 8)}%`;
    fill.classList.toggle("pr-run", s === "running");
    if (job.total) bar.setAttribute("aria-valuenow", String(p)); else bar.removeAttribute("aria-valuenow");

    clear(notes);
    if (s === "queued") notes.append(note("info", t("prompt.job.queued")));
    if (s === "waiting_gpu") notes.append(note("info", t("prompt.job.gpu")));
    if (job.error) {
      notes.append(note("err", h("b", null, job.error.title || job.error.code), job.error.advice ? h("div", null, job.error.advice) : null,
        job.error.raw ? h("details", null, h("summary", null, t("prompt.job.raw")), h("pre", { class: "pr-pre" }, job.error.raw)) : null));
    }
    for (const w of job.warnings || []) notes.append(note("warn", w));

    drawAsk();
    keyed(units, job.units, (u) => u.n, makeUnit, drawUnit);
    drawFoot();
    drawInfo();
    onState?.(job);
  }

  function tick() {
    if (!job) return;
    const from = job.started || job.created, to = job.ended || Date.now();
    time.textContent = job.state === "queued" ? "" : fmtDur(Math.max(0, (to - from) / 1000));
  }

  function drawInfo() {
    clear(info);
    const row = (k, v) => v && info.append(h("div", { class: "pr-kv" }, h("span", null, k), h("span", null, v)));
    if (job.skill) {
      row(t("prompt.job.skill"), `${job.skill.id} ${job.skill.version}`);
      row(t("prompt.job.profile"), `${job.skill.profile}${job.skill.reason ? `：${job.skill.reason}` : ""}`);
      row(t("prompt.job.sections"), (job.skill.sections || []).map((x) => `${x.id} (${x.tokens})`).join("、"));
    }
    row(t("prompt.job.model"), job.llm?.model ? `${job.llm.model}，${t("prompt.job.ctx", { n: job.llm.n_ctx })}` : "");
    row(t("prompt.job.degraded"), (job.llm?.degraded || []).join("、"));
    const used = job.llm?.experience || {};
    row(t("prompt.job.experience"), [used.manual ? t("prompt.job.expMine") : "", used.rules ? t("prompt.job.expRules", { n: used.rules }) : ""].filter(Boolean).join("、"));
    const calls = job.calls || [];
    if (calls.length) row(t("prompt.job.calls"), t("prompt.job.callsText", { n: calls.length, a: calls.reduce((x, c) => x + (c.in || 0), 0), b: calls.reduce((x, c) => x + (c.out || 0), 0) }));
    more.hidden = !info.childNodes.length;
  }

  // ---- question of a single prompt: who is the person ----
  let askKey = "";
  function drawAsk() {
    const a = job.state === "needs_input" ? job.ask : null, key = a ? `${a.step}:${a.round}:${job.rev}` : "";
    if (key === askKey) return;
    askKey = key;
    clear(asks);
    if (!a) return;
    if (a.step !== "who") { asks.append(note("warn", t("prompt.ask.other"))); return; }
    const list = h("div", { class: "pr-who" });
    for (const p of a.data.people || []) {
      const b = h("button", { type: "button", class: "pr-who-b" }, p.thumb ? h("img", { src: thumbUrl(p.thumb, 320), alt: "" }) : null, h("span", null, s2t(p.look || p.id)));
      b.addEventListener("click", async () => {
        [...list.children].forEach((x) => { x.disabled = true; });
        b.classList.add("on");
        const ok = await call("/answer", { step: "who", base_rev: job.rev, data: { id: p.id } });
        if (ok) onAnswer?.();
        if (!ok) { b.classList.remove("on"); [...list.children].forEach((x) => { x.disabled = false; }); }
      });
      list.append(b);
    }
    asks.append(h("div", { class: "pr-ask" }, h("b", null, t("prompt.ask.who")), h("p", { class: "hint" }, t("prompt.ask.whoHint")), list));
  }

  // ---- units ----
  const inBox = () => applyOn() && draftOf.get(wsOf()).stamp?.job === id;     // the same text twice on one page confuses
  const isOpen = (u) => opened.get(u.n) ?? (!inBox() && job.units.length <= 4 ? !!u.prompt : u.state === "fail");

  function makeUnit(u) {
    const title = h("button", { type: "button", class: "pr-u-title", "aria-expanded": "false" });
    title.addEventListener("click", () => {
      const now = job.units.find((x) => x.n === u.n);
      if (now?.prompt || now?.errors.length) { opened.set(u.n, !isOpen(now)); drawUnit(node, now); }
    });
    const node = h("article", { class: "pr-unit" }, title, h("div", { class: "pr-u-body" }));
    return node;
  }

  function drawUnit(node, u) {
    const title = node.firstChild, body = node.lastChild, open = isOpen(u), full = !!u.prompt || u.errors.length > 0;
    node.dataset.state = u.state;
    clear(title);
    title.setAttribute("aria-expanded", String(open));
    title.disabled = !full;
    title.append(h("span", { class: `badge ${UNIT_BADGE[u.state] || "b-mut"}` }, t(`prompt.ustate.${u.state}`)),
      h("span", { class: "pr-u-name" }, u.title ? s2t(u.title) : t(job.kind === "single" ? (job.units.length > 1 ? "prompt.unit.part" : "prompt.unit.one") : "prompt.unit.block", { n: u.n })),
      h("span", { class: "hint pr-num" }, [u.seconds ? t("prompt.unit.length", { t: fmtDur(u.seconds) }) : "", u.tries > 1 ? t("prompt.unit.tries", { n: u.tries }) : "", u.edited ? t("prompt.unit.edited") : "",
        u.errors.length ? t("prompt.unit.errors", { n: u.errors.length }) : "", u.warnings.length ? t("prompt.unit.warnings", { n: u.warnings.length }) : ""].filter(Boolean).join(" · ")));
    if (!open || !full) { body.hidden = true; return; }
    body.hidden = false;
    let b = bodies.get(u.n);
    if (!b) { b = makeBody(body, u.n); bodies.set(u.n, b); }
    b.update(u);
  }

  function makeBody(host, n) {
    let unit = null, editing = false;
    const draft = job.input.draft, cards = withOwnSound(new Map(Object.entries(draft.cards || {})), draft.form.audio);
    const list = h("ul", { class: "pr-find" });
    const ed = mountEditor(host, { value: "", readonly: true, rows: 5, label: t("prompt.unit.part", { n }), cards: () => (isFrame(draft) ? null : cards) });
    const trad = h("div", { class: "pr-zh" });
    const editB = btn(t("prompt.edit"), () => { editing = true; ed.setReadonly(false); ed.focus(); buttons(); }, { ic: "edit" });
    const saveB = btn(t("prompt.save"), (e, b) => busy(b, save()), { kind: "primary" });
    const undoB = btn(t("prompt.cancel"), () => { editing = false; ed.set(unit.prompt); ed.setReadonly(true); buttons(); });
    const again = btn(t("prompt.unit.rewrite"), () => rewrite(), { ic: "refresh" });
    const skipB = btn("", (e, b) => busy(b, call(`/units/${n}/skip`, { skip: unit.state !== "skip", base_rev: unit.rev })));
    const copyB = btn(t("prompt.copy"), () => copyText(unit.prompt), { ic: "copy" });
    host.append(list, trad, h("div", { class: "row pr-foot" }, editB, saveB, undoB, again, skipB, copyB));

    async function save(force = false) {
      const prompt = ed.get();
      let rev = unit.rev;
      try {
        if (force) rev = (await get(path(id))).units.find((x) => x.n === n).rev;
        const got = await put(path(id, `/units/${n}`), { prompt, base_rev: rev });
        editing = false;
        ed.setReadonly(true);
        job.units = job.units.map((x) => (x.n === n ? got.unit : x));
        onRedo?.();
        patchRev = patchOf = -1;
        draw();
        watch.pull();
        events.poke();
      } catch (e) {
        if (e.code !== "conflict") { toast(errText(e), { kind: "error" }); return; }
        const got = await ask({ title: t("prompt.conflict"), body: t("prompt.conflictUnit"),
          buttons: [{ id: "mine", label: t("prompt.useMine"), kind: "primary" }, { id: "theirs", label: t("prompt.useTheirs"), kind: "ghost" }] });
        if (got?.id === "mine") await save(true);
        else if (got?.id === "theirs") { editing = false; ed.setReadonly(true); watch.pull(); draw(); }
      }
    }
    async function rewrite() {
      const got = await ask({ title: t("prompt.unit.rewrite"), body: t("prompt.unit.rewriteHint"), input: { value: "", placeholder: t("prompt.unit.rewritePh") },
        buttons: [{ id: "ok", label: t("prompt.unit.rewrite"), kind: "primary" }, { id: "no", label: t("prompt.cancel"), kind: "ghost" }] });
      const row = got?.id === "ok" && await call(`/units/${n}/rewrite`, { note: got.value || "", base_rev: unit.rev });
      if (!row) return;
      if (job.rev < row.rev) job = { ...job, state: row.state };        // the old text is not taken for the new one
      onRedo?.();
      draw();                                                           // it may be finished already
    }
    function buttons() {
      const writing = unit.state === "writing";
      editB.hidden = editing;
      saveB.hidden = undoB.hidden = !editing;
      again.hidden = copyB.hidden = editing;
      skipB.hidden = editing || job.kind === "single" || job.kind === "read_card";
      relabel(skipB, t(unit.state === "skip" ? "prompt.unit.unskip" : "prompt.unit.skip"));
      lock(editB, writing ? t("prompt.unit.busy") : "");
      lock(again, writing ? t("prompt.unit.busy") : job.state === "error" || job.state === "canceled" ? t("prompt.unit.resumeFirst") : "");
      lock(skipB, writing ? t("prompt.unit.busy") : "");
    }
    return {
      unmount: () => ed.unmount(),
      update(u) {
        unit = u;
        if (!editing) ed.set(u.prompt);
        findings(list, u, (line) => ed.line(line));
        clear(trad);
        trad.hidden = !zh || !u.prompt;
        if (!trad.hidden) trad.append(h("span", { class: "flabel" }, t("prompt.zh.title")), h("div", { class: "pr-zh-t" }, u.zh_hant || s2t(u.prompt)));
        buttons();
      },
    };
  }

  // ---- apply ----
  const loadPatch = debounce(async () => {
    const rev = job.rev;
    if (patchRev === rev) return;
    patchRev = rev;
    try { patch = await get(path(id, "/apply")); } catch (e) { patch = { failed: errText(e) }; }
    if (patchRev === rev) patchOf = rev;                    // the text at hand is the one of this revision
    if (!gone) drawFoot();
  }, 50);

  function drawFoot() {
    clear(foot);
    if (job.state !== "done" || !applyOn() || !job.units.some((u) => u.prompt)) return;
    if (patchRev !== job.rev) { loadPatch(); if (!patch) return; }
    if (patch.failed) { foot.append(note("err", patch.failed)); return; }
    const draft = draftOf.get(wsOf()), changes = patchChanges(draft, patch);
    const failed = job.units.some((u) => u.state === "fail"), used = draft.stamp?.job === id;
    const differs = (draft.form.prompt || "").trim() !== (patch.form?.prompt || "").trim();
    if ((!used || differs) && !failed && !using && patchOf === job.rev && refused !== job.rev && auto?.()) { done = { changes, warnings: patch.warnings || [] }; use(); return; }
    const told = used ? done : { changes, warnings: patch.warnings || [] };
    if (told?.changes.length) {
      foot.append(h("div", { class: "pr-changes" }, h("span", { class: "flabel" }, t(used ? "prompt.apply.changed" : "prompt.apply.changes")),
        h("ul", null, told.changes.map((c) => h("li", null, h("b", null, c.label), " ", c.from, " → ", c.to)))));
    }
    for (const w of told?.warnings || []) foot.append(note("warn", w));
    if (failed) foot.append(note("err", t("prompt.apply.failed")));
    const box = draft.form.prompt || "", same = box.trim() === (patch.form?.prompt || "").trim();
    if (same) {
      if (patchOf === job.rev) onSame?.();
      const old = (before?.() || "").trim();
      foot.append(h("div", { class: "row pr-foot" }, h("span", { class: "hint" }, t("prompt.apply.used")),
        old && old !== box.trim() ? btn(t("prompt.apply.back"), () => { putBack(); draw(); }, { ic: "back" }) : null));
      return;
    }
    const b = btn(t(used ? "prompt.apply.again" : failed ? "prompt.apply.anyway" : box.trim() ? "prompt.apply.go" : "prompt.apply.fill"), () => busy(b, use()), { kind: used || failed ? "ghost" : "primary", mini: false });
    if (!used && !failed && box.trim()) foot.prepend(h("p", { class: "pr-new" }, h("b", null, t("prompt.apply.new")), " ", t("prompt.apply.newHint")));
    foot.append(h("div", { class: "row pr-foot" }, b));
  }

  async function use() {
    using = true;
    const ws = wsOf(), was = JSON.parse(JSON.stringify(draftOf.get(ws)));
    try {
      if (fillIn) await fillIn();
      else { await draftOf.flush(ws); await draftOf.apply(ws, { prompt_job: id }); }
      toast(t("prompt.apply.done"), { kind: "ok", action: { label: t("prompt.undo"), run: () => draftOf.replace(ws, was, "undo") } });
      onApply?.(job);
    } catch (e) { refused = job.rev; toast(errText(e), { kind: "error" }); }
    using = false;
    if (!gone) draw();
  }

  const clock = setInterval(() => { if (job && isActive(job.state)) tick(); }, 1000);
  const watch = watchJob(id, (got, err) => {
    if (err) {
      if (!job || err.code === "not_found") {
        gone = err.code === "not_found";
        clear(notes);
        notes.append(note("err", gone ? t("prompt.job.gone") : errText(err)));
        for (const x of [stopB, goOn, zhB, bar, more]) x.hidden = true;
        closeB.disabled = false;
        if (gone) onState?.(null);
      }
      return;
    }
    job = got;
    const ws = wsOf();
    if (!offDraft) offDraft = draftOf.on(ws, debounce(() => { if (!gone && job.state === "done" && !foot.contains(document.activeElement)) drawFoot(); }, 200));
    draw();
  });
  let offDraft = null;
  for (const x of [stopB, goOn, zhB, more]) x.hidden = true;
  badge.textContent = t("prompt.loading");

  return {
    refresh() { draw(); },
    unmount() {
      gone = true;
      clearInterval(clock);
      watch.stop();
      loadPatch.cancel();
      offDraft?.();
      bodies.forEach((b) => b.unmount());
      box.remove();
    },
  };
}

/** Errors and warnings of a check; a click on one with a line number shows that line. */
export function findings(list, { errors = [], warnings = [], fixed = [] }, onLine) {
  clear(list);
  const add = (level, f) => {
    const text = typeof f === "string" ? f : f.text, line = f.line;
    const body = [f.code ? h("code", null, f.code) : null, " ", text, line ? h("span", { class: "hint" }, ` ${t("prompt.line", { n: line })}`) : null];
    const li = h("li", { class: `pr-${level}` });
    if (line && onLine) li.append(h("button", { type: "button", class: "pr-link", onclick: () => onLine(line) }, ...body));
    else li.append(...body.filter((x) => x !== null));
    list.append(li);
  };
  errors.forEach((f) => add("err", f));
  warnings.forEach((f) => add("warn", f));
  fixed.forEach((f) => add("info", f));
  list.hidden = !list.childNodes.length;
}

export async function copyText(text) {
  const ok = await copy(text);
  toast(t(ok ? "prompt.copied" : "prompt.copyFailed"), { kind: ok ? "ok" : "error" });
}
