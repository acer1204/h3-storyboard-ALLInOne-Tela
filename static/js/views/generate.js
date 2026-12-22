// Generate view for the four modes 多圖參考, 人物替換, 首尾幀 and 文生影片.
import { h, debounce } from "../core/dom.js";
import { t } from "../core/i18n.js";
import { ask, busy, emptyState, toast } from "../core/ui.js";
import { icon } from "../core/icons.js";
import * as draft from "../core/draft.js";
import * as check from "../core/check.js";
import * as store from "../core/store.js";
import { go } from "../core/router.js";
import { mountCards } from "../gen/cards.js";
import { mountControls } from "../gen/controls.js";
import { activeExtras } from "../gen/extras.js";
import { mountStage } from "../gen/stage.js";
import { mountTimeline } from "../gen/timeline.js";
import { isSending, issueChip, preview, submit } from "../gen/submit.js";
import { openParams } from "../gen/params.js";
import { LS, ensureCss, errText, isRef, sec, zh } from "../gen/util.js";

const MODES = [["multi", "grid"], ["replace", "swap"], ["fl", "frames"], ["t2v", "text"]];
const KINDS = { multi: ["image", "video", "audio"], replace: ["image", "video", "audio"], fl: ["image", "video"], t2v: ["image", "video"] };
const COLS = { l: 258, r: 284, minL: 200, minR: 220, mid: 320 };
const RIGHT = ["sampling", "output", "advanced"];

const keepGet = (k) => { try { return localStorage.getItem(LS + k) || ""; } catch { return ""; } };
const keepSet = (k, v) => { try { localStorage.setItem(LS + k, v); } catch { /* private window */ } };

export function mount(el, params) {
  ensureCss();
  let ws = params.ws || "multi";
  let parts = [];
  let offs = [];
  let turn = 0;
  let phone = "create";
  let right = RIGHT.includes(keepGet("genTab")) ? keepGet("genTab") : "sampling";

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

  const tabs = h("div", { class: "seg g-seg g-tabs", role: "tablist", "aria-label": t("gen.tabs") }, ...["create", "set", "more"].map((id) => h("button", {
    type: "button", role: "tab", "data-tab": id, onclick: () => showTab(id),
  }, t(`gen.tab.${id}`))));

  const left = h("div", { class: "g-left" });
  const mid = h("div", { class: "g-mid" });
  const rightCol = h("div", { class: "g-right" });
  const gripL = grip("l", t("gen.col.left"));
  const gripR = grip("r", t("gen.col.right"));
  const cols = h("div", { class: "g-cols" }, left, gripL, mid, gripR, rightCol);
  const root = h("div", { class: "g-gen" }, head, tabs, cols);
  el.append(root);

  // ---- widths of the columns ----
  const size = { l: COLS.l, r: COLS.r };
  const kept = keepGet("cols").split(",").map(Number);
  if (kept[0] >= COLS.minL) size.l = kept[0];
  if (kept[1] >= COLS.minR) size.r = kept[1];
  function fit(which = "l") {
    const w = cols.clientWidth;
    if (!w) return;
    const threeCols = rightCol.offsetParent !== null && gripR.offsetParent !== null;
    const room = w - COLS.mid - (threeCols ? 28 : 14);
    const o = { l: Math.max(COLS.minL, size.l), r: Math.max(COLS.minR, size.r) };
    if (threeCols) {
      const other = which === "l" ? "r" : "l";
      o[which] = Math.min(o[which], Math.max(which === "l" ? COLS.minL : COLS.minR, room - o[other]));
    } else o.l = Math.min(o.l, Math.max(COLS.minL, room));
    size.l = o.l;
    size.r = o.r;
    cols.style.setProperty("--g-l", `${Math.round(o.l)}px`);
    cols.style.setProperty("--g-r", `${Math.round(o.r)}px`);
    gripL.setAttribute("aria-valuenow", Math.round(o.l));
    gripR.setAttribute("aria-valuenow", Math.round(o.r));
  }
  function grip(side, label) {
    const g = h("div", { class: "g-grip", role: "separator", tabindex: 0, "aria-orientation": "vertical", "aria-label": label, title: t("gen.col.note"),
      "aria-valuemin": side === "l" ? COLS.minL : COLS.minR, "aria-valuemax": 700 });
    const keep = () => keepSet("cols", `${Math.round(size.l)},${Math.round(size.r)}`);
    g.addEventListener("pointerdown", (e) => {
      if (e.button) return;
      e.preventDefault();
      g.setPointerCapture(e.pointerId);
      const x = e.clientX;
      const from = size[side];
      const move = (m) => { size[side] = from + (m.clientX - x) * (side === "l" ? 1 : -1); fit(side); };
      const up = () => { g.removeEventListener("pointermove", move); g.classList.remove("on"); keep(); };
      g.classList.add("on");
      g.addEventListener("pointermove", move);
      g.addEventListener("pointerup", up, { once: true });
      g.addEventListener("pointercancel", up, { once: true });
    });
    g.addEventListener("dblclick", () => { size.l = COLS.l; size.r = COLS.r; fit(); keepSet("cols", ""); });
    g.addEventListener("keydown", (e) => {
      const s = { ArrowLeft: -16, ArrowRight: 16 }[e.key];
      if (!s) return;
      e.preventDefault();
      size[side] += side === "l" ? s : -s;
      fit(side);
      keep();
    });
    return g;
  }
  const watcher = new ResizeObserver(debounce(() => fit(), 60));
  watcher.observe(cols);

  function showTab(id) {
    phone = id;
    root.dataset.tab = id;
    for (const b of tabs.children) { const on = b.dataset.tab === id; b.classList.toggle("on", on); b.setAttribute("aria-selected", on); b.tabIndex = on ? 0 : -1; }
  }
  tabs.addEventListener("keydown", (e) => {
    const dir = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
    if (!dir) return;
    const list = [...tabs.children];
    const to = list[(list.findIndex((b) => b.dataset.tab === phone) + dir + list.length) % list.length];
    showTab(to.dataset.tab);
    to.focus();
  });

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
  const panel = (cls, tab, title, ...kids) => h("section", { class: `panel g-p ${cls}`, "data-tab": tab }, title ? h("h3", null, title) : null, ...kids);
  const place = (cls, tab) => h("div", { class: `g-p ${cls}`, "data-tab": tab });

  function build() {
    turn++;
    const mine = ws;
    const mode = ws;
    root.dataset.ws = ws;
    heading.textContent = t(`gen.mode.${mode}`);
    hint.textContent = t(`gen.modeHint.${mode}`);
    for (const b of modes.children) { const on = b.dataset.mode === mode; b.classList.toggle("on", on); if (on) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current"); }

    // left
    const models = h("div");
    const loras = h("div");
    left.append(panel("g-pmodels", "set", t("gen.p.models"), models, loras));
    part(models, t("gen.p.models"), () => import("../shell/modelbar.js").then((m) => (x) => m.mountModels(x, { ws: mine })));
    part(loras, "LoRA", () => import("../shell/modelbar.js").then((m) => (x) => m.mountLoras(x, { ws: mine })));
    if (KINDS[mode].length) {
      const cards = panel("g-pcards", "create", t("gen.p.media"));
      left.append(cards);
      parts.push(mountCards(cards, { ws, kinds: KINDS[mode], roles: isRef(mode) }));
    }
    const common = panel("g-pcommon", "set", t("gen.p.common"));
    left.append(common);
    parts.push(mountControls(common, { ws, groups: ["common", "window"] }));

    // centre
    const stage = place("g-pstage", "create");
    const line = place("g-pline", "create");
    const prompt = place("g-pprompt", "create");
    const bar = h("div", { class: "g-bar", role: "group", "aria-label": t("gen.submit") });
    const batch = place("g-pbatch", "create");
    mid.append(stage, line, prompt, bar, batch);
    parts.push(mountStage(stage, { ws }));
    if (isRef(mode)) parts.push(mountTimeline(line, { ws, card: "video:1" }));
    part(prompt, t("gen.p.prompt"), () => import("../prompt/panel.js").then((m) => (x) => m.mountPrompt(x, { ws: mine })));
    submitBar(bar);
    part(batch, t("gen.p.batch"), () => import("../records/batch.js").then((m) => (x) => m.mountBatch(x, { ws: mine })));

    // right
    const strip = h("div", { class: "tabs", role: "tablist", "aria-label": t("gen.p.more") });
    const ctl = h("div", { class: "g-tabbed" });
    const more = panel("g-pmore", "more", "", strip, ctl);
    rightCol.append(more);
    parts.push(mountControls(ctl, { ws, groups: RIGHT }));
    const btns = RIGHT.map((id) => {
      const b = h("button", { type: "button", class: "tab", role: "tab", "data-id": id, onclick: () => showRight(id) }, t(`gen.right.${id}`));
      strip.append(b);
      return b;
    });
    strip.addEventListener("keydown", (e) => {
      const dir = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
      if (!dir) return;
      const to = btns[(RIGHT.indexOf(right) + dir + btns.length) % btns.length];
      showRight(to.dataset.id);
      to.focus();
    });
    showRight = (id) => {
      right = id;
      keepSet("genTab", id);
      ctl.dataset.show = id;
      btns.forEach((b) => { const on = b.dataset.id === id; b.classList.toggle("on", on); b.setAttribute("aria-selected", on); b.tabIndex = on ? 0 : -1; });
    };
    showRight(right);
    const count = () => {
      const n = activeExtras(draft.get(mine)).length;
      btns[2].textContent = n ? `${t("gen.right.advanced")} · ${n}` : t("gen.right.advanced");
    };
    offs.push(draft.on(ws, count));
    count();
    if (isRef(mode)) {
      const face = panel("g-pface", "more", "");
      rightCol.append(face);
      parts.push(mountControls(face, { ws, groups: ["face"] }));
    }
    offs.push(check.watch(ws));
    fit();
  }
  let showRight = () => {};

  function submitBar(bar) {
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
    bar.append(send, add, auto, look, h("div", { class: "g-barrow" }, why, chip));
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
      if (r && root.dataset.tab !== "create") showTab("create");
      draw();
    }
    function draw() {
      const x = reason();
      if (!send.classList.contains("busy")) send.disabled = !!x;
      const off = store.get("online") === false;
      for (const b of [add, auto, look]) if (!b.classList.contains("busy")) b.disabled = off;
      const pf = check.get(mine);
      const n = pf?.numbers;
      const bits = x ? [x] : check.state(mine).error ? [t("gen.checkFailed", { text: errText(check.state(mine).error) })]
        : n ? [t("gen.frames", { n: n.frames }), sec(n.seconds), n.size, n.steps ? t("gen.steps", { n: n.steps }) : "", n.windowed ? t("gen.window.count", { n: n.windows.length }) : "",
          pf.reload?.will ? t("gen.modelReload", { what: (pf.reload.changes || []).map(zh).join("、") }) : ""] : [t("gen.checking")];
      const text = bits.filter(Boolean).join(" · ");
      if (why.textContent !== text) why.textContent = text;
      why.classList.toggle("bad", !!x || !!check.state(mine).error);
    }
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
    for (const x of [left, mid, rightCol]) x.replaceChildren();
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

  /** Brings the tab with a field to the front; the control itself is focused by core/focus.js. */
  const focus = (e) => {
    if (e.detail?.ws !== ws) return;
    let name = String(e.detail.field || "");
    while (name) {
      const hit = [...root.querySelectorAll("[data-field]")].find((x) => x.dataset.field === name);
      if (hit) {
        const tab = hit.closest(".g-p")?.dataset.tab;
        if (tab) showTab(tab);
        const group = hit.closest(".g-group")?.dataset.group;
        if (RIGHT.includes(group)) showRight(group);
        return;
      }
      name = name.includes(".") ? name.slice(0, name.lastIndexOf(".")) : "";
    }
    if (/^form\.(prompt|neg|looks)/.test(e.detail.field || "")) showTab("create");
  };
  window.addEventListener("h3:focus", focus);

  showTab("create");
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
      watcher.disconnect();
      window.removeEventListener("h3:focus", focus);
      root.remove();
    },
  };
}
