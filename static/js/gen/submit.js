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
import { byCuts } from "./cuts.js";
import { ACTIVE, cardLabel, clone, ensureCss, errText, issueText, num, sec, span, write, zh } from "./util.js";

// ---- actions of an issue --------------------------------------------------------------------------------

const foreign = new Map();
/** fn(ws, issue, action) for ids that belong to another module; a result of true = done, check again. */
export function registerAction(id, fn) { foreign.set(id, fn); }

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
  keep(ctx, issue) { ctx.confirm.add(issue.code); return true; },
  back(ctx, issue) { if (!ctx.own) focusField(ctx.ws, issue.field, issue.block); return false; },
  async split_shots(ctx) {
    const r = await post("/api/prompt/split_shots", { text: ctx.d.form.prompt, windows: ctx.pf?.numbers?.windows || [] });
    ctx.set("form.prompt", r.text);
    (r.warnings || []).forEach((w) => toast(w, { kind: "warn" }));
    toast(t("gen.split.done", { n: r.parts }), { kind: "ok" });
    return true;
  },
  keep_prompt(ctx) { ctx.set("stamp", null); return true; },
  new_seed(ctx) { ctx.set("seed.mode", "random"); return true; },
  show(ctx, issue) { if (issue.details?.job) go("history", issue.details.job); return false; },
  ratio(ctx, issue) { ctx.set("form.ratio", issue.details.value); return true; },
  async copy_link(ctx, issue) {
    const ok = await copy(issue.details?.link || "");
    toast(t(ok ? "gen.copied" : "gen.copyFailed"), { kind: ok ? "ok" : "error" });
    return "stay";
  },
  goto(ctx, issue) { if (issue.details?.route) go(issue.details.route); return false; },
};

const known = (id) => id in own || foreign.has(id);
async function act(ctx, issue, action) {
  try {
    if (action.id in own) return await own[action.id](ctx, issue, action);
    return await foreign.get(action.id)?.(ctx.ws, issue, action);
  } catch (e) { toast(errText(e), { kind: "error" }); return "stay"; }
}

const actionsOf = (issue) => (issue.actions || []).filter((a) => known(a.id));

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
    const list = actionsOf(issue);
    if (!list.some((a) => a.id === "keep")) list.push({ id: "keep", label: t("gen.act.keep") });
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
  const label = { block: "gen.lv.block", confirm: "gen.lv.confirm", warn: "gen.lv.warn" }[issue.level];
  const row = h("li", { class: `g-issue lv-${issue.level}` }, h("span", { class: `badge ${issue.level === "block" ? "b-err" : "b-warn"}` }, t(label)),
    h("div", null, h("p", null, issue.block ? `${t("gen.blockN", { n: issue.block })} ` : "", issueText(issue))));
  const btns = h("div", { class: "g-btns" });
  const jump = issue.field && !ctx.own && !actionsOf(issue).some((a) => a.id === "back");
  if (jump) {
    btns.append(h("button", { type: "button", class: "btn ghost mini", onclick: () => { done(false); focusField(ctx.ws, issue.field, issue.block); } }, t("gen.goto")));
  }
  for (const a of actionsOf(issue)) {
    if (a.id === "keep" && !inSubmit) continue;
    btns.append(h("button", {
      type: "button", class: "btn ghost mini", onclick: async (e) => {
        const b = e.currentTarget;
        b.disabled = true;
        const r = await act(ctx, issue, a);
        b.disabled = false;
        if (r !== "stay") done(r === true);
      },
    }, a.label || t(`gen.act.${a.id}`)));
  }
  if (btns.childElementCount) row.lastChild.append(btns);
  return row;
}

function blocked(ctx, issues) {
  return new Promise((resolve) => {
    let result = false;
    const s = sheet({
      title: t("gen.blocked.title", { n: issues.length }),
      body: h("ul", { class: "g-issues" }, ...issues.map((i) => issueRow(ctx, i, { inSubmit: true, done: (again) => { result = again; s.close(); } }))),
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
    for (let round = 0; round < 30; round++) {
      let issues = told;
      told = null;
      if (!issues) {
        ctx.pf = ctx.own ? await post("/api/preflight", { draft: ctx.d }) : await check.now(ws);
        if (!ctx.pf) return null;
        issues = ctx.pf.issues || [];
      }
      const stop = issues.filter((i) => i.level === "block");
      if (stop.length) {
        if (stop.length === 1 && !actionsOf(stop[0]).length && stop[0].field && !ctx.own) {
          toast(issueText(stop[0]), { kind: "error" });
          focusField(ws, stop[0].field, stop[0].block);
          return null;
        }
        if (await blocked(ctx, stop)) continue;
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
  const issues = () => [...(check.get(ws)?.issues || [])].sort((a, b) => rank(a) - rank(b));
  const rank = (i) => ["block", "confirm", "warn"].indexOf(i.level);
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
    const all = issues();
    const bad = all.filter((i) => i.level === "block").length;
    chip.className = `g-chip ${!pf ? "wait" : bad ? "bad" : all.length ? "warn" : "ok"}`;
    const text = !pf ? t("gen.chip.wait") : bad ? t("gen.chip.bad", { n: bad, m: all.length }) : all.length ? t("gen.chip.warn", { n: all.length }) : t("gen.chip.ok");
    count.textContent = text;
    chip.firstChild.replaceWith(icon(pf && !all.length ? "check" : "warn", 14));
    fill();
  };
  const off = check.on(ws, sync);
  el.append(chip);
  sync();
  return { unmount() { off(); close?.(); chip.remove(); } };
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
      ["gen.pv.preset", `${zh(e.preset_name || e.preset)} · ${n.steps ? t("gen.steps", { n: n.steps }) : t("gen.stepsAuto")} · CFG ${num(e.cfg)}`],
      ["gen.pv.audio", t(`gen.audio.${e.audio}`) + (e.audio_reason ? ` (${e.audio_reason})` : "")],
      ["gen.pv.fill", e.autofill ? t("gen.pv.fillYes") : t("gen.pv.fillNo") + (e.autofill_reason ? ` (${e.autofill_reason})` : "")],
      ["gen.pv.face", t(e.face === "white" ? "gen.face.white" : "gen.face.off")],
      ["gen.pv.sent", (pf.cards.sent || []).map(cardLabel).join("、") || t("gen.none")],
      ["gen.pv.unsent", (pf.cards.unsent || []).map((x) => `${cardLabel(x.card)} (${x.reason})`).join("、")],
      ["gen.pv.loras", (pf.loras || []).map((l) => `${l.lora.split(/[\\/]/).pop()} × ${num(l.strength)}`).join("\n")],
      ["gen.pv.triggers", pf.triggers],
      ["gen.pv.reload", pf.reload?.will ? t("gen.modelReload", { what: pf.reload.changes.map(zh).join("、") }) : t("gen.pv.noReload")],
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

