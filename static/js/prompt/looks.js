// 人物／環境卡 (form.looks) and 寫進提示詞.
import { h, clear } from "../core/dom.js";
import { t } from "../core/i18n.js";
import { s2t } from "../core/s2t.js";
import { post } from "../core/api.js";
import * as draftOf from "../core/draft.js";
import * as check from "../core/check.js";
import { sheet, ask, toast } from "../core/ui.js";
import { tagOf, addSentences } from "./syntax.js";
import { PERSON, PLACE, PERSON_KEYS, PLACE_KEYS } from "./vocab.js";
import { btn, lock, sw, note, isFrame, llmStatus, llmWhy, errText } from "./bits.js";
import { cardThumb, kindLabel } from "./editor.js";
import { startPromptJob, waitJob, cancelJob } from "./job.js";

const LIMIT = 80;
const clean = (s) => String(s || "").replace(/[<>()（）\r\n]+/g, " ").replace(/\s+/g, " ").trim().slice(0, LIMIT);
const values = (s) => String(s || "").split("、").map((x) => x.trim()).filter(Boolean);
const some = (look, keys) => keys.some((k) => (look?.[k] || "").trim());
export const hasLook = (look) => !!look && (some(look, PERSON_KEYS) || some(look, PLACE_KEYS));

/** Rules of F091: no empty strings, an empty card disappears unless the user said "not a background". */
function store(ws, n, look) {
  const out = {};
  for (const k of [...PERSON_KEYS, ...PLACE_KEYS]) { const v = clean(look[k]); if (v) out[k] = v; }
  const place = some(out, PLACE_KEYS), person = some(out, PERSON_KEYS);
  if (n > 1) {
    if (typeof look.scene === "boolean") out.scene = look.scene;
    else if (place && !person) out.scene = true;
  }
  const all = { ...(draftOf.get(ws).form.looks || {}) };
  if (place || person || out.scene === false) all[String(n)] = out; else delete all[String(n)];
  draftOf.patch(ws, "form.looks", all, "looks");
  return out;
}

function describe(look, { tag = "", scene = false } = {}) {
  const out = [];
  const L = (k) => (look[k] || "").trim();
  if (some(look, PERSON_KEYS)) {
    const bits = [L("who"), `${L("hairColor")}${L("hair")}`, L("top") && `上身穿${L("top")}`, L("bottom") && `下身穿${L("bottom")}`,
      L("acc") && `配饰：${L("acc")}`, L("other")].filter(Boolean);
    out.push(`${tag ? `${tag} 里的人物` : "人物"}：${bits.join("，")}。`);
  }
  if (some(look, PLACE_KEYS)) {
    const bits = [L("place"), L("time"), L("weather"), L("light"), L("mood") && `气氛${L("mood")}`, L("envOther")].filter(Boolean);
    out.push(`${tag && scene ? `背景用 ${tag} 的场景` : "画面背景"}：${bits.join("，")}。`);
  }
  return out;
}

/** Sentences of all look cards, Simplified Chinese. */
export function lookSentences(draft) {
  const frame = isFrame(draft);
  return Object.keys(draft.form.looks || {}).sort((a, b) => a - b).flatMap((n) => {
    const key = `image:${n}`;
    if (!frame && !draft.cards[key]) return [];
    return describe(draft.form.looks[n], { tag: frame ? "" : tagOf(key), scene: !!draft.form.looks[n].scene });
  });
}

/** Appends the look cards to the prompt after showing the change. Resolves true when written. */
export async function writeLooks(ws) {
  const draft = draftOf.get(ws), all = lookSentences(draft), old = draft.form.prompt || "";
  const lines = all.filter((x) => !old.includes(x));
  if (!lines.length) { toast(t(all.length ? "prompt.looks.already" : "prompt.looks.none"), { kind: "info" }); return false; }
  const next = addSentences(old, lines);
  const view = h("pre", { class: "pr-pre" });
  next.split("\n").forEach((x, i) => {
    if (i) view.append("\n");
    view.append(lines.includes(x) ? h("ins", null, x) : x);
  });
  const got = await ask({
    title: t("prompt.looks.write"),
    body: h("div", null, h("p", { class: "ph" }, t("prompt.looks.writeHint")), view),
    buttons: [{ id: "ok", label: t("prompt.looks.write"), kind: "primary" }, { id: "no", label: t("prompt.cancel"), kind: "ghost" }],
  });
  if (got?.id !== "ok") return false;
  const was = draftOf.get(ws).stamp;
  const put = (text, stamp, origin) => draftOf.edit(ws, (set) => { set("form.prompt", text); set("stamp", stamp); }, origin);
  put(next, was?.ask_sha ? { ...was, ask_sha: was.ask_sha.slice(0, 32) } : was, "looks");       // the prompt says it now
  toast(t("prompt.looks.written"), { kind: "ok", action: { label: t("prompt.undo"), run: () => put(old, was, "undo") } });
  return true;
}

/** Look card of picture n. */
export function openLooks(ws, n) {
  const key = `image:${n}`, tag = tagOf(key);
  let look = { ...(draftOf.get(ws).form.looks?.[n] || {}) };
  let page = some(look, PLACE_KEYS) && !some(look, PERSON_KEYS) ? "place" : "person";
  let job = "", shut = false;
  const card = draftOf.get(ws).cards[key];

  const head = h("div", { class: "pr-lk-head" }, card ? cardThumb(key, card) : null,
    h("div", { class: "pr-grow" }, h("b", null, kindLabel(key)), h("div", { class: "hint pr-cut" }, card ? card.name || "" : t("prompt.looks.noCard"))));
  const tabs = h("div", { class: "tabs", role: "tablist" });
  const fields = h("div", { class: "pr-lk-fields" });
  const sum = h("div", { class: "pr-lk-sum" });
  const notes = h("div", { "aria-live": "polite" });
  const tabOf = {};
  for (const id of ["person", "place"]) {
    const b = h("button", { type: "button", class: "tab", role: "tab" }, t(`prompt.looks.${id}`));
    b.addEventListener("click", () => { page = id; draw(); });
    b.addEventListener("keydown", (e) => {
      if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
      page = page === "person" ? "place" : "person";
      draw();
      tabOf[page].focus();
    });
    tabs.append(b);
    tabOf[id] = b;
  }

  const scene = sw(look.scene, t("prompt.looks.scene"), (on) => { look.scene = on; save(); });
  const read = btn(t("prompt.looks.read"), () => (job ? stop() : readPicture()), { ic: "magic" });
  const put = btn(t("prompt.looks.insert", { tag }), () => {
    window.dispatchEvent(new CustomEvent("h3:prompt-insert", { detail: { ws, text: tag } }));
    box.close();
  }, { ic: "plus" });
  const write = btn(t("prompt.looks.write"), async () => { await commit(); await writeLooks(ws); }, { ic: "edit" });
  const wipe = btn(t("prompt.looks.clear"), () => { look = {}; save(); draw(); }, { ic: "trash" });

  function save() { look = { ...store(ws, n, look) }; summary(); }

  /** Finish a text field that still has the focus. */
  async function commit() {
    const a = document.activeElement;
    if (a && fields.contains(a) && a._commit) await a._commit();
  }

  function row(f) {
    const chips = h("div", { class: "pr-chips" });
    const inp = h("input", { class: "inp", maxlength: String(LIMIT), "aria-label": t(`prompt.look.${f.key}`), placeholder: t("prompt.looks.free") });
    const paint = () => {
      const now = values(look[f.key]);
      [...chips.children].forEach((b, i) => {
        const on = f.many ? now.includes(f.list[i]) : (look[f.key] || "") === f.list[i];
        b.classList.toggle("on", on);
        b.setAttribute("aria-pressed", String(on));
      });
      if (document.activeElement !== inp) inp.value = s2t(look[f.key] || "");
    };
    for (const v of f.list) {
      const b = h("button", { type: "button", class: "fchip" }, s2t(v));
      b.addEventListener("click", () => {
        const now = values(look[f.key]);
        if (f.many) look[f.key] = (now.includes(v) ? now.filter((x) => x !== v) : [...now, v]).join("、");
        else look[f.key] = look[f.key] === v ? "" : v;
        save();
        paint();
      });
      chips.append(b);
    }
    // What the user types is Traditional; the model gets Simplified Chinese.
    let last = "";
    inp._commit = async () => {
      const typed = clean(inp.value);
      if (typed === s2t(look[f.key] || "") || typed === last) return;
      last = typed;
      let text = typed;
      try { if (/[\u3400-\u9fff]/.test(typed)) text = (await post("/api/prompt/hans", { text: typed })).text; } catch { /* keep it as typed */ }
      look[f.key] = clean(text);
      last = "";
      save();
      paint();
    };
    inp.addEventListener("change", inp._commit);
    paint();
    return h("div", { class: "fld", "data-field": `form.looks.${n}.${f.key}` },
      h("span", { class: "flabel" }, t(`prompt.look.${f.key}`), f.many ? h("i", null, t("prompt.looks.many")) : null), chips, inp);
  }

  function draw() {
    for (const id of ["person", "place"]) {
      const on = id === page, full = some(look, id === "person" ? PERSON_KEYS : PLACE_KEYS);
      tabOf[id].classList.toggle("on", on);
      tabOf[id].setAttribute("aria-selected", String(on));
      tabOf[id].tabIndex = on ? 0 : -1;
      tabOf[id].textContent = t(`prompt.looks.${id}`) + (full ? " ✓" : "");
    }
    clear(fields);
    if (page === "place") {
      if (n > 1) fields.append(scene.el);
      else fields.append(h("p", { class: "hint" }, t("prompt.looks.firstCard")));
    }
    fields.append(...(page === "person" ? PERSON : PLACE).map(row));
    summary();
  }

  function summary() {
    const draft = draftOf.get(ws);
    scene.set(!!look.scene);
    for (const id of ["person", "place"]) tabOf[id].textContent = t(`prompt.looks.${id}`) + (some(look, id === "person" ? PERSON_KEYS : PLACE_KEYS) ? " ✓" : "");
    clear(sum);
    const text = describe(look, { tag: isFrame(draft) ? "" : tag, scene: !!look.scene }).join("\n");
    sum.append(h("span", { class: "flabel" }, t("prompt.looks.send")), h("p", { class: "pr-lk-text" }, text || t("prompt.looks.empty")));
    wipe.disabled = !hasLook(look) && look.scene === undefined;
    write.disabled = !hasLook(look);
    const why = [];
    if (isFrame(draft)) why.push(t("prompt.looks.frame"));
    else if (some(look, PERSON_KEYS)) {
      const first = Object.keys(draft.form.looks || {}).map(Number).sort((a, b) => a - b).find((k) => some(draft.form.looks[k], PERSON_KEYS));
      if (first !== n) why.push(t("prompt.looks.onlyFirst", { n: first }));
      else if (n !== 1) why.push(t("prompt.looks.toFirst"));
    }
    for (const i of check.get(ws)?.issues || []) if (i.code === "looks_unused" || i.code === "looks_env_dropped") why.push(i.text);
    clear(hints);
    if (hasLook(look)) for (const w of new Set(why)) hints.append(note("warn", w));
  }
  const hints = h("div");

  function stop() { if (job) cancelJob(job); }
  async function readPicture() {
    clear(notes);
    lock(read, t("prompt.why.wait"));
    const why = llmWhy(await llmStatus());
    if (why) { lock(read, ""); notes.append(note("err", why)); return; }
    try {
      await draftOf.flush(ws);
      job = await startPromptJob("read_card", ws, { card: key });
      if (!job) return;
      lock(read, "");
      read.querySelector("span").textContent = t("prompt.looks.stop");
      const line = note("info", h("span", { class: "pr-spin" }), h("span", null, t("prompt.looks.reading")));
      notes.append(line);
      const done = await waitJob(job, (row) => { if (row.state === "waiting_gpu") line.lastChild.textContent = t("prompt.state.waiting_gpu"); });
      clear(notes);
      if (shut) return;
      if (done.state !== "done") {
        if (done.state === "error") notes.append(note("err", done.error?.title || t("prompt.state.error"), done.error?.advice ? h("div", { class: "hint" }, done.error.advice) : null));
        return;
      }
      merge(done.result?.looks || {}, done.result?.desc || "");
    } catch (e) {
      clear(notes);
      notes.append(note("err", errText(e)));
    } finally {
      job = "";
      lock(read, "");
      read.querySelector("span").textContent = t("prompt.looks.read");
    }
  }
  function merge(found, desc) {
    const keys = [...PERSON_KEYS, ...PLACE_KEYS].filter((k) => clean(found[k]));
    const kept = keys.filter((k) => look[k] && look[k] !== clean(found[k]));
    for (const k of keys) if (!look[k]) look[k] = clean(found[k]);
    if (n > 1 && typeof found.scene === "boolean" && look.scene === undefined) look.scene = found.scene;
    const c = draftOf.get(ws).cards[key];
    if (c && desc && !c.desc) draftOf.patch(ws, `cards.${key}.desc`, desc, "looks");
    save();
    draw();
    if (!keys.length) notes.append(note("warn", t("prompt.looks.nothing")));
    else if (!kept.length) notes.append(note("ok", t("prompt.looks.filled", { n: keys.length })));
    else notes.append(note("info", h("span", null, t("prompt.looks.kept", { n: kept.length })), btn(t("prompt.looks.useAll"), () => {
      for (const k of kept) look[k] = clean(found[k]);
      save();
      draw();
      clear(notes);
    })));
  }

  const body = h("div", { class: "pr-lk" }, head, tabs, fields, sum, hints, notes,
    h("div", { class: "row pr-foot" }, read, put, write, h("span", { class: "pr-grow" }), wipe));
  put.hidden = isFrame(draftOf.get(ws)) || !card;
  read.hidden = !card;
  draw();
  const off = check.on(ws, summary);
  const box = sheet({ title: t("prompt.looks.title", { n }), body, wide: true, onClose: () => { shut = true; commit(); off(); stop(); } });
  return box;
}

