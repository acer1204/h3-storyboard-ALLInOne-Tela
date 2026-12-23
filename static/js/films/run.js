// Sending a film and following its newest job; used by the md view and by the packs.
import { t } from "../core/i18n.js";
import { get, post } from "../core/api.js";
import * as store from "../core/store.js";
import * as draft from "../core/draft.js";
import * as check from "../core/check.js";
import { go } from "../core/router.js";
import { toast, ask, busy } from "../core/ui.js";
import { submit, preview, issueChip } from "../gen/submit.js";
import { mountCards } from "../gen/cards.js";
import { E, put, btn, badge, fld, select, toggle, scope, hint, errText } from "./util.js";
import { isActive, jobText, jobTone } from "./states.js";
import { settle } from "./plan.js";

/** Options that decide how the pieces become one film. */
export function mountJoin(el, { ws }) {
  const s = scope(), pack = ws === "pack";
  const d = () => draft.get(ws);
  let cards = null;
  const join = select([["auto", t("films.join.auto")], ...(pack ? [] : [["plugin", t("films.join.plugin")]]), ["own", t("films.join.own")], ["none", t("films.join.none")]], "auto", (v) => draft.patch(ws, "film.join", v, "films"));
  const sound = select([["auto", t("films.sound.auto")], ["keep", t("films.sound.keep")], ...(pack ? [] : [["source", t("films.sound.source")]]), ["card:audio:1", t("films.sound.card")]], "auto", (v) => draft.patch(ws, "film.sound", v, "films"));
  const cut = toggle(t("films.join.cut"), true, (on) => draft.patch(ws, "film.cut", on, "films"), { "data-field": "film.cut" });
  const song = E("div", { class: "fm-song" });
  const joinHint = hint("");
  put(el, E("div", { class: "fm-g2" }, fld(t("films.join.title"), E("div", null, join, joinHint), { field: "film.join" }), fld(t("films.sound.title"), sound, { field: "film.sound" })), pack ? cut : null, song);
  function draw() {
    const f = d().film, whole = !pack && d().form.md.render === "whole";
    if (document.activeElement !== join) join.value = pack && f.join === "plugin" ? "own" : f.join;
    if (document.activeElement !== sound) sound.value = pack && f.sound === "source" ? "auto" : f.sound;
    join.disabled = whole; sound.disabled = whole || f.join === "none"; cut.box.checked = f.cut; cut.box.disabled = f.join === "none";
    joinHint.textContent = whole ? t("films.join.whole") : t(`films.join.hint.${f.join}`);
    const need = pack && f.sound === "card:audio:1" && f.join !== "none";
    if (need && !cards) cards = mountCards(song, { ws, kinds: ["audio"], roles: false });
    if (!need && cards) { cards.unmount(); cards = null; put(song); }
  }
  s.add(draft.on(ws, draw));
  draw();
  return { unmount() { s.end(); if (cards) cards.unmount(); el.replaceChildren(); } };
}

/** Sticky bar with 生成. reason() gives the text why it cannot start, "" = ready. before() writes waiting edits; false stops. */
export function mountBar(el, { ws, reason, title, before = async () => true }) {
  const s = scope();
  const start = E("button", { type: "button", class: "btn fm-go", on: { click: run } }, t("films.run.go"));
  const look = E("button", { type: "button", class: "btn ghost", on: { click: async () => { if (await before()) preview(ws); } } }, t("films.run.preview"));
  const why = E("span", { class: "hint fm-why", role: "status", id: `fm-why-${ws}` });
  const chip = E("span", { class: "fm-chipbox" });
  start.setAttribute("aria-describedby", why.id);
  put(el, start, look, chip, why);
  el.classList.add("fm-bar");
  s.add(check.watch(ws));
  s.add(issueChip(chip, { ws }));
  let running = false;

  function text() {
    if (store.get("online") === false) return t("films.why.server");
    const st = store.get("status");
    if (st && st.comfy && !st.comfy.online) return t("films.why.comfy");
    return reason ? reason() : "";
  }
  function draw() {
    const x = text();
    start.disabled = running || !!x;
    look.disabled = store.get("online") === false;
    if (why.textContent !== x) why.textContent = x;
    start.title = x;
  }
  async function run() {
    if (running) return null;
    running = true;
    try {
      if (!(await before())) return null;
      const x = text();
      if (x) { toast(x, { kind: "warn" }); return null; }
      draw();
      const r = await busy(start, submit(ws, { title: title ? title() : undefined }));
      return r;
    } catch (e) { toast(errText(e), { kind: "error" }); return null; } finally { running = false; draw(); }
  }
  for (const k of ["online", "status"]) s.add(store.on(k, draw));
  s.add(draft.on(ws, draw));
  s.listen(window, "h3:submit", () => { if (el.isConnected) run(); });
  draw();
  return { draw, run, unmount() { s.end(); el.replaceChildren(); } };
}

/** What a film is rendered from, in a fixed order of keys; without names and what only the AI reads. */
function content(d) {
  const { prompt, looks, md: { name, path, ...md }, ...form } = d.form;
  return JSON.stringify([form, md, Object.entries(d.cards || {}).map(([k, c]) => [k, c.file, c.trim, c.opts]).sort(), d.models, d.loras, d.recipe, d.must, d.triggers],
    (_, v) => (v && typeof v === "object" && !Array.isArray(v) ? Object.fromEntries(Object.entries(v).sort()) : v));
}

/** A stopped film goes on with the content it was started with: asks when there is other content by now. mine(): the md is that film's. */
async function goOn(id, mine) {
  if (!(await settle())) return false;
  await draft.flush("md");
  const then = (await get(`/api/jobs/${id}`)).draft, now = draft.get("md");
  if (content(then) === content(now) || (then.form.md.text !== now.form.md.text && !mine())) return true;
  const a = await ask({ title: t("films.job.resume_q"), body: t("films.job.resume_body"), buttons: [{ id: "cancel", label: t("films.cancel"), kind: "ghost" }, { id: "yes", label: t("films.job.resume_yes"), kind: "primary" }] });
  return !!a;
}

/**
 * What can be done with the newest film once it has ended: go on after a stop, join the finished pieces, open the record.
 * While it runs the line is hidden, because the stage below shows the progress and the cancel button.
 */
export function mountJobLine(el, { ws, mine = () => true }) {
  let row = null, sig = "";
  el.classList.add("fm-job");
  const act = (name, body, done, before) => async (ev) => {
    const b = ev.currentTarget, id = row.id;
    try {
      if (before && !(await busy(b, before(id)))) return;
      const r = await busy(b, post(`/api/jobs/${id}/${name}`, body(), { timeout: 60000 }));
      for (const w of r.warnings || []) toast(typeof w === "string" ? w : w.text, { kind: "warn", ms: 9000 });
      toast(done, { kind: "ok" });
    } catch (e) { toast(errText(e), { kind: "error" }); }
  };
  const soundOf = () => { const f = draft.get(ws).film.sound; return f === "auto" ? "keep" : f; };
  function draw() {
    el.hidden = !row || isActive(row);
    if (el.hidden) { sig = ""; return; }
    const n = (row.done_blocks || []).length;
    const now = JSON.stringify([row.id, row.state, n, row.next, row.film_state, row.error, row.blocks]);
    if (now === sig) { el.hidden = !el.firstChild; return; }
    sig = now;
    el.replaceChildren();
    // a finished film has all its actions in the stage below
    const stopped = ["error", "canceled"].includes(row.state) && row.next !== null && row.next !== undefined;
    const canJoin = n > 1 && !(ws === "md" && draft.get(ws).form.md.render === "whole") && ["none", "error"].includes(row.film_state);
    const e = row.error;
    if (row.state === "done" && !canJoin && row.film_state !== "error") { el.hidden = true; return; }
    put(el, badge(jobText(row), jobTone(row)), E("span", { class: "fm-grow" }, t("films.job.count", { n, total: row.blocks }),
      e ? E("span", { class: "fm-bad" }, ` ${e.block ? `${t("films.block_n", { n: e.block })}：` : ""}${e.title || e.code}`) : null,
      row.film_state === "error" ? E("span", { class: "fm-bad", text: ` ${t("films.job.film_failed")}` }) : null),
    E("span", { class: "row" },
      stopped ? btn(t("films.job.resume", { n: row.next }), act("resume", () => ({}), t("films.job.resumed"), ws === "md" ? (x) => goOn(x, mine) : null), { ic: "play", kind: "mini" }) : null,
      canJoin ? btn(t("films.job.join"), act("join", () => ({ sound: soundOf() }), t("films.job.join_started")), { ic: "merge" }) : null,
      btn(t("films.job.show"), () => go("history", { id: row.id }), { ic: "eye" })));
  }
  draw();
  return { set(r) { row = r; draw(); }, unmount() { el.replaceChildren(); } };
}
