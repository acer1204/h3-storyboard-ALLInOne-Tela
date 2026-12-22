// Generate view for the four modes 多圖參考, 人物替換, 首尾幀 and 文生影片.
import { h } from "../core/dom.js";
import { t } from "../core/i18n.js";
import { ask, busy, emptyState, toast } from "../core/ui.js";
import { icon } from "../core/icons.js";
import * as draft from "../core/draft.js";
import * as check from "../core/check.js";
import * as store from "../core/store.js";
import { go } from "../core/router.js";
import { mountCards } from "../gen/cards.js";
import { mountSettings } from "../gen/settings.js";
import { mountStage } from "../gen/stage.js";
import { mountTimeline } from "../gen/timeline.js";
import { isSending, issueChip, preview, submit } from "../gen/submit.js";
import { openParams } from "../gen/params.js";
import { ensureCss, errText, isRef, sec, zh } from "../gen/util.js";

const MODES = [["multi", "grid"], ["replace", "swap"], ["fl", "frames"], ["t2v", "text"]];
const KINDS = { multi: ["image", "video", "audio"], replace: ["image", "video", "audio"], fl: ["image", "video"], t2v: ["image", "video"] };


export function mount(el, params) {
  ensureCss();
  let ws = params.ws || "multi";
  let parts = [];
  let offs = [];
  let turn = 0;

  // ---- frame, stays when the mode changes ----
  const heading = h("h1", { class: "vh" });
  const hint = h("p", { class: "vs" });
  const modes = h("nav", { class: "seg g-seg g-modes", "aria-label": t("gen.modes") }, ...MODES.map(([id, ic], i) => h("button", {
    type: "button", title: `Alt+${i + 1}`, "data-mode": id, onclick: () => go("gen", { mode: id }),
  }, icon(ic, 15), h("span", null, t(`gen.mode.${id}`)))));
  const saved = h("span", { class: "g-saved", role: "status" });
  const bParams = h("button", { type: "button", class: "btn ghost mini", "aria-haspopup": "menu", onclick: () => openParams(bParams, ws) }, icon("sliders", 14), h("span", null, t("gen.ps.title")));
  const bReset = h("button", { type: "button", class: "btn ghost mini", onclick: () => reset() }, icon("restore", 14), h("span", null, t("gen.reset")));
  const head = h("header", { class: "g-top" }, h("div", { class: "g-toptext" }, heading, hint), h("div", { class: "g-btns" }, saved, bParams, bReset), modes);

  const page = h("div", { class: "g-page" });
  const root = h("div", { class: "g-gen" }, head, page);
  el.append(root);

  async function reset() {
    const q = await ask({
      title: t("gen.reset"), body: t("gen.reset.text", { name: t(`gen.mode.${ws}`) }),
      buttons: [{ id: "cancel", label: t("gen.cancel"), kind: "ghost" }, { id: "ok", label: t("gen.reset"), kind: "danger" }],
    });
    if (!q) return;
    const where = ws;
    const before = draft.get(where);
    try {
      await busy(bReset, draft.reset(where));
      toast(t("gen.reset.done"), { kind: "ok", action: { label: t("gen.undo"), run: () => draft.replace(where, before, "undo") } });
    } catch (e) { toast(errText(e), { kind: "error" }); }
  }

  // ---- parts of one mode ----
  /** A part of another module; when it cannot be loaded only its own place shows an error. */
  function part(host, name, load) {
    const mine = turn;
    host.replaceChildren(emptyState({ kind: "loading", text: t("gen.loading") }));
    load().then((make) => {
      if (mine !== turn) return;
      host.replaceChildren();
      const r = make(host);
      if (r) parts.push(r);
    }).catch((e) => {
      console.error(e);
      if (mine !== turn) return;
      host.replaceChildren(emptyState({ kind: "error", title: t("gen.part.failed", { name }), text: errText(e), action: { label: t("gen.reload"), run: () => location.reload() } }));
    });
    return host;
  }
  const panel = (cls, title, ...kids) => h("section", { class: `panel g-p ${cls}` }, title ? h("h3", null, title) : null, ...kids);
  const place = (cls) => h("div", { class: `g-p ${cls}` });
  /** One column from top to bottom: media, words, settings, rare settings, results. */
  function build() {
    turn++;
    const mine = ws;
    const mode = ws;
    root.dataset.ws = ws;
    heading.textContent = t(`gen.mode.${mode}`);
    hint.textContent = t(`gen.modeHint.${mode}`);
    for (const b of modes.children) { const on = b.dataset.mode === mode; b.classList.toggle("on", on); if (on) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current"); }

    const bar = h("div", { class: "g-bar", role: "group", "aria-label": t("gen.submit") });
    page.append(bar);

    if (KINDS[mode].length) {
      const cards = panel("g-pcards", t("gen.p.media"));
      page.append(cards);
      parts.push(mountCards(cards, { ws, kinds: KINDS[mode], roles: isRef(mode) }));
    }
    if (isRef(mode)) {
      const line = place("g-pline");
      page.append(line);
      parts.push(mountTimeline(line, { ws, card: "video:1" }));
    }

    const prompt = place("g-pprompt");
    page.append(prompt);
    part(prompt, t("gen.p.prompt"), () => import("../prompt/panel.js").then((m) => (x) => m.mountPrompt(x, { ws: mine })));

    const later = (name, make) => (host) => { part(host, name, () => import("../shell/modelbar.js").then(make)); return null; };
    const set = place("g-pset");
    page.append(set);
    parts.push(mountSettings(set, {
      ws, models: later(t("gen.p.models"), (m) => (x) => m.mountModels(x, { ws: mine })), loras: later("LoRA", (m) => (x) => m.mountLoras(x, { ws: mine })),
    }));

    const stage = place("g-pstage");
    const batch = place("g-pbatch");
    page.append(stage, batch);
    parts.push(mountStage(stage, { ws, quiet: true }));
    part(batch, t("gen.p.batch"), () => import("../records/batch.js").then((m) => (x) => m.mountBatch(x, { ws: mine })));
    submitBar(bar, stage);
    offs.push(check.watch(ws));
  }

  function submitBar(bar, stage) {
    const mine = ws;
    const send = h("button", { type: "button", class: "btn g-send", title: "Ctrl+Enter", onclick: () => run() }, icon("play", 15), h("span", null, t("gen.submit")));
    const lazy = (name, label, icn, fn) => {
      const b = h("button", { type: "button", class: "btn ghost", title: t(`${label}.note`) }, icon(icn, 15), h("span", null, t(label)));
      b.addEventListener("click", async () => {
        try { await busy(b, import("../records/batch.js").then((m) => fn(m))); } catch (e) { toast(errText(e), { kind: "error" }); }
        draw();
      });
      return b;
    };
    const add = lazy("add", "gen.addList", "addlist", (m) => m.addToBatch(mine));
    const auto = lazy("auto", "gen.auto1", "magic", (m) => m.autoRun(mine));
    const look = h("button", { type: "button", class: "btn ghost", onclick: () => preview(mine) }, icon("eye", 15), h("span", null, t("gen.preview")));
    const chip = h("span", { class: "g-chipbox" });
    const why = h("p", { class: "g-barnote", role: "status" });
    // the results stand at the end of the page: this leads there
    const see = h("button", { type: "button", class: "btn ghost g-see", hidden: true, onclick: () => stage.scrollIntoView({ block: "start", behavior: "smooth" }) }, icon("down", 15), h("span"));
    bar.append(send, auto, add, look, h("div", { class: "g-barrow" }, why, see, chip));
    parts.push(issueChip(chip, { ws }));
    const reason = () => {
      if (store.get("online") === false) return t("gen.offline");
      const st = store.get("status");
      if (st?.comfy && !st.comfy.online) return t("gen.comfyOff");
      return "";
    };
    async function run() {
      const x = reason();
      if (x) { toast(x, { kind: "warn" }); return; }
      if (isSending(mine)) return;
      const r = await busy(send, submit(mine));
      if (r) stage.scrollIntoView({ block: "start", behavior: "smooth" });
      draw();
    }
    function draw() {
      const x = reason();
      if (!send.classList.contains("busy")) send.disabled = !!x;
      const off = store.get("online") === false;
      for (const b of [add, auto, look]) if (!b.classList.contains("busy")) b.disabled = off;
      const now = stage.firstChild?.dataset.now || "";
      see.hidden = !["live", "result", "error"].includes(now);
      see.lastChild.textContent = see.hidden ? "" : t(`gen.see.${now}`);
      const pf = check.get(mine);
      const n = pf?.numbers;
      const bits = x ? [x] : check.state(mine).error ? [t("gen.checkFailed", { text: errText(check.state(mine).error) })]
        : n ? [t("gen.frames", { n: n.frames }), sec(n.seconds), n.size, n.steps ? t("gen.steps", { n: n.steps }) : "", n.windowed ? t("gen.window.count", { n: n.windows.length }) : "",
          pf.reload?.will ? t("gen.modelReload", { what: (pf.reload.changes || []).map(zh).join("、") }) : ""] : [t("gen.checking")];
      const text = bits.filter(Boolean).join(" · ");
      if (why.textContent !== text) why.textContent = why.title = text;
      why.classList.toggle("bad", !!x || !!check.state(mine).error);
    }
    const eye = new MutationObserver(draw);
    eye.observe(stage, { subtree: true, attributeFilter: ["data-now"] });
    offs.push(() => eye.disconnect());
    const key = () => { if (bar.isConnected) run(); };
    window.addEventListener("h3:submit", key);
    offs.push(() => window.removeEventListener("h3:submit", key), check.on(ws, draw), store.on("online", draw), store.on("status", draw));
    draw();
  }

  function tear() {
    turn++;
    parts.forEach((p) => { try { (typeof p === "function" ? p : p.unmount)?.call(p); } catch (e) { console.error(e); } });
    offs.forEach((f) => f());
    parts = [];
    offs = [];
    page.replaceChildren();
  }

  function drawSaved() {
    const open = draft.unsaved(ws);
    const bad = draft.saveError(ws);
    saved.textContent = open ? t(bad ? "gen.saved.failed" : "gen.saved.no") : t("gen.saved.yes");
    saved.title = bad || "";
    saved.classList.toggle("bad", open && !!bad);
  }
  const offSaved = store.on("unsaved", drawSaved);
  const slow = setInterval(drawSaved, 3000);

  build();
  drawSaved();
  return {
    update(next) {
      const to = next.ws || next.mode || ws;
      if (to === ws) return;
      tear();
      ws = to;
      build();
      drawSaved();
    },
    unmount() {
      tear();
      offSaved();
      clearInterval(slow);
      root.remove();
    },
  };
}
