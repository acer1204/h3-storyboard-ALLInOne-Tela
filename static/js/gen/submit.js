// Sending a draft: check, questions with their actions, job. Also the issue chip and the preview.
import { h, uid } from "../core/dom.js";
import { has, t } from "../core/i18n.js";
import { post } from "../core/api.js";
import { copy, popover, sheet, toast } from "../core/ui.js";
import { icon } from "../core/icons.js";
import * as draft from "../core/draft.js";
import * as check from "../core/check.js";
import * as store from "../core/store.js";
import { focusField } from "../core/focus.js";
import { go } from "../core/router.js";
import { byCuts, toFilm } from "./cuts.js";
import { ACTIVE, cardLabel, clone, ensureCss, errText, issueText, num, presetName, sec, span, write, zh } from "./util.js";

// ---- actions of an issue --------------------------------------------------------------------------------

const foreign = new Map();
/** fn(ws, issue, action, ctx) for ids that belong to another module; a result of true = done, check again. */
export function registerAction(id, fn) { foreign.set(id, fn); }
let extra = null;
/** fn(ws) -> issue or null: a question that only the page can ask, before anything is checked or sent. */
export function registerQuestion(fn) { extra = fn; }
/** Asks it, if there is one; true = go on. */
export async function askFirst(ws, ctx = context(ws, null)) {
  ensureCss();
  const issue = extra?.(ws);
  return !issue || question(ctx, issue);
}

// Handlers get ctx {ws, own, d, set(path, value), confirm}. true = something changed, check again;
// "stay" = keep the dialog open; anything else ends the sending.
const own = {
  trim10(ctx) {
    const c = ctx.d.cards["video:1"];
    if (!c) return false;
    const [a] = span(c);
    ctx.set("cards.video:1.trim", [a, Math.round((a + 10) * 10) / 10]);
    return true;
  },
  async by_cuts(ctx) { await byCuts(ctx.ws, ctx.own ? ctx.d : null); return false; },
  windows(ctx) { ctx.set("form.window.on", true); return true; },
  seconds10(ctx) { ctx.set("form.seconds", 10); return true; },
  keep(ctx, issue) {
    ctx.confirm.add(issue.code);
    if (["cards_changed", "wish_changed"].includes(issue.code) && !ctx.own) own.keep_prompt(ctx, issue);        // decided once, not at every press
    return true;
  },
  back(ctx, issue) { if (!ctx.own) focusField(ctx.ws, issue.field, issue.block); return false; },
  async split_shots(ctx) {
    const r = await post("/api/prompt/split_shots", { text: ctx.d.form.prompt, windows: ctx.pf?.numbers?.windows || [] });
    ctx.set("form.prompt", r.text);
    (r.warnings || []).forEach((w) => toast(w, { kind: "warn" }));
    toast(t("gen.split.done", { n: r.parts }), { kind: "ok" });
    return true;
  },
  /** The text stays for what is there now. The stamp says so, so that the next change is asked about again. */
  keep_prompt(ctx, issue) {
    const { stamp } = ctx.d, now = issue?.details?.stamp;
    if (stamp?.job) foreign.get("text_decided")?.(stamp.job);
    ctx.set("stamp", stamp && now && Object.keys(now).length ? { ...stamp, ...now } : null);
    return true;
  },
  new_seed(ctx) { ctx.set("seed.mode", "random"); return true; },
  show(ctx, issue) { if (issue.details?.job) go("history", issue.details.job); return false; },
  ratio(ctx, issue) { ctx.set("form.ratio", issue.details.value); return true; },
  async copy_link(ctx, issue) {
    const ok = await copy(issue.details?.link || "");
    toast(t(ok ? "gen.copied" : "gen.copyFailed"), { kind: ok ? "ok" : "error" });
    return "stay";
  },
  to_film(ctx) { toFilm(ctx.ws); return false; },
  async ai_write(ctx) {
    // the button of the panel also puts the finished text into the empty box, the bare action does not
    const b = document.querySelector("#view .pr-go .btn");
    if (b && !b.disabled) b.click(); else await foreign.get("rewrite")?.(ctx.ws);
    focusField(ctx.ws, "ai.wish");
    return false;
  },
  async ai_auto(ctx) { await (await import("../records/batch.js")).autoRun(ctx.ws); return false; },
  goto(ctx, issue) { if (issue.details?.route) go(issue.details.route); return false; },
};

const FIXES = ["ratio", "trim10", "seconds10", "windows"];   // repair a blocked draft; the sending goes on after them

const known = (id) => id in own || foreign.has(id);
async function act(ctx, issue, action) {
  try {
    if (action.id in own) return await own[action.id](ctx, issue, action);
    return await foreign.get(action.id)?.(ctx.ws, issue, action, ctx);
  } catch (e) { toast(errText(e), { kind: "error" }); return "stay"; }
}

const PAGES = ["multi", "replace", "fl", "t2v"];
/** Ways out that only the page knows: the AI panel and the view 長片換人. */
function ownWays(ctx, issue) {
  if (ctx.own || !PAGES.includes(ctx.ws)) return [];
  if (issue.code === "prompt_empty" && ctx.d.ai.wish.trim()) return [{ id: "ai_auto" }, { id: "ai_write" }];
  if (issue.code === "long_pass" && ctx.ws === "replace") return [{ id: "to_film" }];
  return [];
}
const actionsOf = (ctx, issue) => [...ownWays(ctx, issue), ...(issue.actions || []).filter((a) => known(a.id))];
/** Without a prompt the first box is the place to go. */
const fieldOf = (ctx, issue) => (issue.code === "prompt_empty" && PAGES.includes(ctx.ws) && !ctx.d.ai.wish.trim() ? "ai.wish" : issue.field);

function context(ws, given) {
  const ctx = {
    ws, own: !!given, confirm: new Set(), pf: null, copy: given ? clone(given) : null,
    get d() { return this.copy || draft.get(ws); },
    set(path, value) { if (this.copy) write(this.copy, path, value); else draft.patch(ws, path, value, "action"); },
  };
  return ctx;
}

// ---- dialogs before sending ------------------------------------------------------------------------------

const DANGER = ["keep"];
// Steps that are simply still open on a fresh page, and facts that need no action: neither shall look like an error.
const TODO = ["media_missing", "video1_missing", "remake_media_missing", "ratio_required", "prompt_empty", "first_missing", "last_missing"];
const NOTE = ["audio_generated", "autofill_on", "autofill_off", "reload", "save_forced", "neg_inactive", "cfg_windows"];
/** block, todo, confirm, warn or note */
const kindOf = (i, mode) => (i.level === "block" ? (TODO.includes(i.code) ? "todo" : "block")
  : i.code === "same_graph" ? "note" : i.level === "warn" && NOTE.includes(i.code) && !(i.code === "autofill_on" && mode === "replace") ? "note" : i.level);
/** Without the ratio question while video 1 is missing: the clip answers it. */
const real = (issues) => (issues.some((i) => i.code === "video1_missing") ? issues.filter((i) => i.code !== "ratio_required") : issues);

export function windowTable(windows) {
  return h("table", { class: "g-table" },
    h("thead", null, h("tr", null, ...["gen.win.no", "gen.win.range", "gen.win.adds"].map((k) => h("th", { scope: "col" }, t(k))))),
    h("tbody", null, ...windows.map((w, i) => h("tr", null, h("td", null, String(i + 1)),
      h("td", null, `${num(w.start / 24)}–${sec(w.end / 24)}`), h("td", null, `${num(w.new_start / 24)}–${sec(w.new_end / 24)}`)))));
}

/** One question; resolves to true when the check shall run again. */
function question(ctx, issue) {
  return new Promise((resolve) => {
    let result = false;
    const list = actionsOf(ctx, issue);
    if (issue.level === "confirm" && !list.some((a) => a.id === "keep")) list.push({ id: "keep", label: t("gen.act.keep") });
    const choices = list.map((a) => {
      const b = h("button", { type: "button", class: `g-choice${DANGER.includes(a.id) ? " keep" : ""}` },
        h("b", null, a.label || t(`gen.act.${a.id}`)), note(a.id, issue.code));
      b.addEventListener("click", async () => {
        b.disabled = true;
        const r = await act(ctx, issue, a);
        b.disabled = false;
        if (r === "stay") return;
        result = r === true;
        s.close();
      });
      return b;
    });
    const n = ctx.pf?.numbers;
    const s = sheet({
      title: t(has(`gen.ask.${issue.code}`) ? `gen.ask.${issue.code}` : "gen.ask.title"),
      body: h("div", { class: "g-sheet" }, h("p", null, issueText(issue)),
        issue.code === "window_parts" && n?.windows?.length ? windowTable(n.windows) : null,
        h("div", { class: "g-choices" }, ...choices)),
      buttons: [{ id: "cancel", label: t("gen.cancel"), kind: "ghost" }],
      onClose: () => resolve(result),
    });
  });
}
function note(id, code) {
  const key = has(`gen.actNote.${id}.${code}`) ? `gen.actNote.${id}.${code}` : `gen.actNote.${id}`;
  return has(key) ? h("small", null, t(key)) : null;
}

/** Row of an issue: level, text, jump, actions. */
function issueRow(ctx, issue, { done, inSubmit = false }) {
  const kind = kindOf(issue, ctx.d?.form.mode);
  const label = { block: "gen.lv.block", todo: "gen.lv.todo", confirm: "gen.lv.confirm", warn: "gen.lv.warn", note: "gen.lv.note" }[kind];
  const row = h("li", { class: `g-issue lv-${issue.level}` }, h("span", { class: `badge ${{ block: "b-err", note: "b-mut" }[kind] || "b-warn"}` }, t(label)),
    h("div", null, h("p", null, issue.block ? `${t("gen.blockN", { n: issue.block })} ` : "", issueText(issue))));
  const btns = h("div", { class: "g-btns" });
  const jump = issue.field && !ctx.own && issue.code !== "same_graph" && !actionsOf(ctx, issue).some((a) => ["back", "ai_write"].includes(a.id));
  let go_ = null;
  if (jump) {
    go_ = h("button", { type: "button", class: "btn ghost mini", onclick: () => { done(false); focusField(ctx.ws, fieldOf(ctx, issue), issue.block); } }, t(kind === "note" ? "gen.look" : "gen.goto"));
  }
  for (const a of actionsOf(ctx, issue)) {
    if (a.id === "keep" && !inSubmit) continue;
    btns.append(h("button", {
      type: "button", class: `btn mini${inSubmit && a.id !== "keep" ? "" : " ghost"}`, onclick: async (e) => {
        const b = e.currentTarget;
        b.disabled = true;
        const r = await act(ctx, issue, a);
        b.disabled = false;
        if (r !== "stay") done(r === true);
      },
    }, a.label || t(`gen.act.${a.id}`)));
  }
  if (go_) btns.append(go_);
  if (btns.childElementCount) row.lastChild.append(btns);
  return row;
}

function blocked(ctx, issues) {
  return new Promise((resolve) => {
    let result = false;
    const s = sheet({
      title: t("gen.blocked.title", { n: issues.length }),
      body: h("div", { class: "g-sheet" },
        h("ul", { class: "g-issues" }, ...issues.map((i) => issueRow(ctx, i, { inSubmit: true, done: (again) => { result = again; s.close(); } }))),
        issues.some((i) => actionsOf(ctx, i).some((a) => FIXES.includes(a.id))) ? h("p", { class: "g-note" }, t("gen.blocked.goesOn")) : null),
      buttons: [{ id: "cancel", label: t("gen.close"), kind: "ghost" }],
      onClose: () => resolve(result),
    });
  });
}

// ---- sending ----------------------------------------------------------------------------------------------

const busyWs = new Set();
export const isSending = (ws) => busyWs.has(ws);
const mark = (ws, on) => { if (on) busyWs.add(ws); else busyWs.delete(ws); store.set("g.sending", [...busyWs]); };

/** Checks and sends a draft. Resolves to {id, state, seed} or null when it was not sent. */
export async function submit(ws, { draft: given = null, confirm = [], title = "", item = "" } = {}) {
  ensureCss();
  if (busyWs.has(ws)) return null;
  if (store.get("online") === false) { toast(t("gen.offline"), { kind: "error" }); return null; }
  mark(ws, true);
  const ctx = context(ws, given);
  confirm.forEach((c) => ctx.confirm.add(c));
  const idem = uid(); // one id per press: repeating the request can never start a second render
  let told = null;    // issues of a refused request, shown before the next check
  try {
    if (!given && !await askFirst(ws, ctx)) return null;
    for (let round = 0; round < 30; round++) {
      let issues = told;
      told = null;
      if (!issues) {
        ctx.pf = ctx.own ? await post("/api/preflight", { draft: ctx.d }) : await check.now(ws);
        if (!ctx.pf) return null;
        issues = ctx.pf.issues || [];
      }
      const stop = real(issues).filter((i) => i.level === "block");
      if (stop.length) {
        if (stop.length === 1 && !actionsOf(ctx, stop[0]).length && stop[0].field && !ctx.own) {
          toast(issueText(stop[0]), { kind: kindOf(stop[0]) === "todo" ? "warn" : "error" });
          focusField(ws, fieldOf(ctx, stop[0]), stop[0].block);
          return null;
        }
        if (stop.length === 1 && ownWays(ctx, stop[0]).length ? await question(ctx, stop[0]) : await blocked(ctx, stop)) continue;
        return null;
      }
      const open = issues.find((i) => i.level === "confirm" && !ctx.confirm.has(i.code));
      if (open) {
        if (await question(ctx, open)) continue;
        return null;
      }
      try {
        const a = await send({ draft: ctx.d, confirm: [...ctx.confirm], idem, title, item });
        if (!ctx.own && a.seed_next != null && ["inc", "dec"].includes(ctx.d.seed.mode)) draft.patch(ws, "seed.value", a.seed_next, "submit");
        const ahead = [...(store.get("jobs")?.values() || [])].filter((r) => r.id !== a.id && ACTIVE.includes(r.state)).length;
        toast(ahead ? t("gen.sent.queued", { n: ahead }) : t("gen.sent.ok"), { kind: "ok", action: { label: t("gen.sent.show"), run: () => go("jobs") } });
        return a;
      } catch (e) {
        if ((e.code === "needs_confirm" || e.code === "preflight_failed") && e.details?.issues?.length) { told = e.details.issues; continue; }
        throw e;
      }
    }
  } catch (e) {
    toast(errText(e), { kind: "error" });
  } finally { mark(ws, false); }
  return null;
}

/** The answer may get lost although the job was stored: ask again with the same id. */
async function send(body) {
  for (let i = 0; ; i++) {
    try { return await post("/api/jobs", body); } catch (e) {
      if (i >= 2 || !(e.status === 0 || e.status === 504) || e.code === "aborted") throw e;
      await new Promise((r) => setTimeout(r, 1500 * (i + 1)));
    }
  }
}

// ---- chip with the number of issues ---------------------------------------------------------------------------

export function issueChip(el, { ws }) {
  ensureCss();
  const count = h("span");
  const chip = h("button", { type: "button", class: "g-chip" }, icon("warn", 14), count);
  let list = null;
  let close = null;
  const ctx = context(ws, null);
  const kind = (i) => kindOf(i, draft.get(ws)?.form.mode);
  const issues = () => real(check.get(ws)?.issues || []).sort((a, b) => rank(a) - rank(b));
  const rank = (i) => ["block", "todo", "confirm", "warn", "note"].indexOf(kind(i));
  const fill = () => {
    if (!list) return;
    ctx.pf = check.get(ws);
    const all = issues();
    list.replaceChildren(...(all.length ? all.map((i) => issueRow(ctx, i, { done: (again) => { if (!again) close?.(); } })) : [h("li", { class: "g-meta" }, t("gen.chip.none"))]));
  };
  chip.addEventListener("click", () => {
    if (close) { close(); return; }
    list = h("ul", { class: "g-issues" });
    fill();
    close = popover(chip, h("div", { class: "g-pop" }, h("b", null, t("gen.chip.title")), list), () => { close = null; list = null; });
  });
  const sync = () => {
    const pf = check.get(ws);
    const n = { block: 0, todo: 0, confirm: 0, warn: 0, note: 0 };
    for (const i of issues()) n[kind(i)]++;
    const tips = n.confirm + n.warn;
    const [cls, text] = !pf ? ["wait", t("gen.chip.wait")] : n.block ? ["bad", t("gen.chip.bad", { n: n.block + n.todo })] : n.todo ? ["todo", t("gen.chip.todo", { n: n.todo })]
      : tips ? ["warn", t("gen.chip.warn", { n: tips })] : ["ok", n.note ? t("gen.chip.okNotes", { n: n.note }) : t("gen.chip.ok")];
    chip.className = `g-chip ${cls}`;
    count.textContent = text;
    chip.firstChild.replaceWith(icon(cls === "ok" ? "check" : cls === "todo" ? "info" : "warn", 14));
    fill();
  };
  // the two ways to a video, while there is no prompt yet
  const ways = h("p", { class: "g-note g-ways" });
  if (PAGES.includes(ws)) el.closest(".g-bar")?.append(ways);
  const both = () => { ways.textContent = t(store.get("llm")?.configured === false ? "gen.waysOwn" : "gen.ways"); ways.hidden = !!draft.get(ws)?.form.prompt.trim(); };
  const offs = [store.on("llm", both), check.on(ws, sync), draft.on(ws, both)];
  el.append(chip);
  sync();
  both();
  return { unmount() { offs.forEach((f) => f()); close?.(); chip.remove(); ways.remove(); } };
}

// ---- preview ---------------------------------------------------------------------------------------------------

/** 送出前預覽: everything the server calculated, nothing is rendered. */
export async function preview(ws) {
  ensureCss();
  const body = h("div", { class: "g-sheet g-preview" }, h("p", { class: "g-meta" }, t("gen.pv.loading")));
  const s = sheet({
    title: t("gen.pv.title"), wide: true, body,
    buttons: [
      { id: "copy", label: t("gen.pv.copy"), kind: "ghost", run: async () => { const ok = await copy(text); toast(t(ok ? "gen.copied" : "gen.copyFailed"), { kind: ok ? "ok" : "error" }); return false; } },
      { id: "send", label: t("gen.submit"), kind: "primary", run: () => { setTimeout(() => submit(ws), 0); } },
    ],
  });
  let text = "";
  try {
    const pf = await check.now(ws, { fill: true });
    const d = draft.get(ws);
    text = pf.prompt_final || d.form.prompt || "";
    const n = pf.numbers;
    const e = pf.effective;
    const rows = [
      ["gen.pv.size", `${n.size || t("gen.pv.telaSize")}`],
      ["gen.pv.length", `${t("gen.frames", { n: n.frames })} · ${sec(n.seconds)}`],
      ["gen.pv.windows", n.windowed ? t("gen.pv.windowsN", { n: n.windows.length }) : t("gen.pv.one")],
      ["gen.pv.preset", `${presetName(e.preset, e.preset_name)} · ${n.steps ? t("gen.steps", { n: n.steps }) : t("gen.stepsAuto")} · CFG ${num(e.cfg)}`],
      ["gen.pv.audio", t(`gen.audio.${e.audio}`) + (e.audio_reason ? ` (${e.audio_reason})` : "")],
      ["gen.pv.fill", e.autofill ? t("gen.pv.fillYes") : t("gen.pv.fillNo") + (e.autofill_reason ? ` (${e.autofill_reason})` : "")],
      ["gen.pv.face", t(e.face === "white" ? "gen.face.white" : "gen.face.off")],
      ["gen.pv.sent", (pf.cards.sent || []).map(cardLabel).join("、") || t("gen.none")],
      ["gen.pv.unsent", (pf.cards.unsent || []).map((x) => `${cardLabel(x.card)} (${x.reason})`).join("、")],
      ["gen.pv.loras", (pf.loras || []).map((l) => `${l.lora.split(/[\\/]/).pop()} × ${num(l.strength)}`).join("\n")],
      ["gen.pv.triggers", pf.triggers],
      ["gen.pv.reload", pf.reload?.will ? `${t("gen.modelReload")} (${pf.reload.changes.map(zh).join("、")})` : t("gen.pv.noReload")],
      ["gen.pv.memory", n.mem_gb ? `${num(n.mem_gb, 1)} GB` : ""],
      ["gen.pv.file", pf.output?.example || ""],
    ];
    if (pf.film) rows.unshift(["gen.pv.blocks", t("gen.pv.blocksN", { n: pf.film.blocks.filter((x) => x.picked).length, m: pf.film.blocks.length })]);
    body.replaceChildren(...[
      h("dl", { class: "g-dl" }, ...rows.filter((r) => r[1]).flatMap(([k, v]) => [h("dt", null, t(k)), h("dd", null, v)])),
      n.windowed ? windowTable(n.windows) : null,
      h("b", null, t("gen.pv.prompt")),
      text ? h("pre", { class: "g-pre" }, text) : h("p", { class: "g-meta" }, t(d.form.md?.text ? "gen.pv.mdPrompt" : "gen.pv.noPrompt")),
    ].filter(Boolean));
  } catch (e) { body.replaceChildren(h("p", { class: "g-note why" }, t("gen.pv.failed", { text: errText(e) }))); }
  return s;
}

