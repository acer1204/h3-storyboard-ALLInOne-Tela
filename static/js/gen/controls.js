// Parameter groups of the Tela Studio form. The page shows what the server calculated (preflight).
import { h } from "../core/dom.js";
import { has, t } from "../core/i18n.js";
import { fileUrl } from "../core/api.js";
import * as draft from "../core/draft.js";
import * as store from "../core/store.js";
import { setSetting } from "../core/settings.js";
import { icon } from "../core/icons.js";
import { Binder, number, select, seg, toggle, text, line, when, grid } from "./bind.js";
import { mountAdvanced } from "./extras.js";
import {
  LS, cardLabel, cardNo, catalog, ensureCss, filled, freeVideo, jobsOf, modeInfo, num, presetName, presetOf, presetSteps, presetsOf,
  range, refKey, sec, setVideo, zh,
} from "./util.js";

const FRAME_WS = ["md", "pack"]; // the length comes from blocks or shots there

export function mountControls(el, { ws, groups = ["common", "window", "sampling", "output", "advanced", "face"] }) {
  ensureCss();
  const b = new Binder(ws);
  const root = h("div", { class: "g-controls" });
  const undo = [];
  const make = { common, window: windows, sampling, output, advanced: (x) => undo.push(mountAdvanced(x, { ws, b })), face: (x) => undo.push(face(x, b)) };
  for (const g of groups) {
    if (!make[g]) continue;
    const box = h("section", { class: `g-group g-group-${g}` });
    box.dataset.group = g;
    root.append(box);
    make[g](box, b);
  }
  // Open the closed section that holds a field before somebody puts the focus on it.
  const reveal = (e) => {
    if (e.detail?.ws !== ws || !e.detail.field) return;
    let name = e.detail.field;
    while (name) {
      const hit = [...root.querySelectorAll("[data-field]")].find((x) => x.dataset.field === name);
      if (hit) { for (let p = hit.parentElement; p && p !== root; p = p.parentElement) if (p.tagName === "DETAILS") p.open = true; return; }
      name = name.includes(".") ? name.slice(0, name.lastIndexOf(".")) : "";
    }
  };
  window.addEventListener("h3:focus", reveal);
  el.append(root);
  b.sync();
  return {
    unmount() {
      window.removeEventListener("h3:focus", reveal);
      undo.forEach((fn) => fn?.());
      b.destroy();
      root.remove();
    },
  };
}

export const title = (text, ...more) => h("div", { class: "g-sechead" }, h("b", null, text), ...more);

// ---- 常用 ---------------------------------------------------------------------------------------------------

function common(root, b) {
  const { ws } = b;
  const cells = h("div", { class: "g-cells" });
  root.append(cells);
  /** One place of the grid; empty ones take no room. */
  const cell = (cls, ...kids) => {
    const c = h("div", { class: `g-cell ${cls}` }, ...kids);
    cells.append(c);
    b.add(() => { c.hidden = [...c.children].every((x) => x.hidden); });
    return c;
  };
  if (ws !== "fl") cell("full", frames(b));   // there it stands with the pictures (cards.js)

  // length
  const hasVideo = () => !!b.d.cards["video:1"];
  const ours = ["multi", "replace"].includes(ws);
  const timed = !FRAME_WS.includes(ws) && !["story", "rfilm"].includes(ws);
  if (timed) {
    const follow = toggle(b, {
      path: "form.follow", label: t("gen.follow"), show: () => b.ref && hasVideo(),
    });
    const following = () => b.ref && b.form.follow && (hasVideo() || b.mode === "replace");
    const secs = number(b, {
      path: "form.seconds", label: t("gen.seconds"), min: 0.5, max: 3600, step: 0.5, free: true,
      show: () => !following(),
    });
    const quick = h("div", { class: "g-quick" }, ...[3, 5, 8, 10].map((n) => {
      const x = h("button", { type: "button", class: "fchip" }, sec(n));
      x.addEventListener("click", () => b.set("form.seconds", n));
      b.add(() => x.classList.toggle("on", b.form.seconds === n));
      return x;
    }));
    when(b, quick, () => !following());
    cell("", secs, quick, follow, line(b, () => {
      const n = b.pf?.numbers;
      if (!n?.frames || (following() && !hasVideo())) return "";
      return `${following() ? `${t("gen.followOn")} · ` : ""}${t("gen.frames", { n: n.frames })} · ${sec(n.seconds)}`;
    }, "g-result"));
  }

  // picture size
  // Without video 1 there is nothing to follow in 多圖參考: the ratio has to be chosen (issue ratio_required).
  const ask = () => (ws === "multi" && !hasVideo() ? (b.pf?.issues || []).find((i) => i.code === "ratio_required") : null);
  const auto = () => t(ours ? "gen.ratio.autoVideo" : b.mode === "fl" ? (b.form.first ? "gen.ratio.autoFirst" : "gen.ratio.autoTela") : "gen.ratio.autoMedia");
  const wide = () => b.mode === "t2v";      // auto is 16:9 there, one button is enough
  const ratio = seg(b, {
    path: "form.ratio", label: t("gen.ratio"), wrap: true, get: () => (wide() && b.form.ratio === "auto" ? "16:9" : b.form.ratio),
    options: () => [...(wide() || (ws === "multi" && !hasVideo()) ? [] : [["auto", auto()]]), ...(catalog()?.ratios || ["9:16", "3:4", "1:1", "4:3", "16:9", "21:9"]).filter((r) => /^\d+:\d+$/.test(r)).map((r) => [r, r, "", () => shape(r)]), ["custom", t("gen.ratio.custom")]],
    hint: () => (ask() ? t("gen.ratio.pick", { value: ask().details?.value || "16:9" }) : ""),
  });
  const side = select(b, {
    path: "form.side", label: t("gen.side"), show: () => b.form.ratio !== "custom",
    options: () => (catalog()?.sides || range("form.side", {}).values || [480, 544, 640, 736, 864, 1088]).map((s) => [s, String(s)]),
  });
  const snap = (v) => Math.min(4096, Math.max(256, Math.round(v / 32) * 32));
  const custom = grid(
    number(b, { path: "form.cw", label: t("gen.cw"), min: 256, max: 4096, step: 32, free: true, lazy: true, snap }),
    number(b, { path: "form.ch", label: t("gen.ch"), min: 256, max: 4096, step: 32, free: true, lazy: true, snap }));
  when(b, custom, () => b.form.ratio === "custom");
  cell("full", ratio);
  cell("", side, custom, line(b, () => {
    const n = b.pf?.numbers;
    if (!n) return "";
    if (ours && !hasVideo() && b.form.ratio === "auto") return "";
    return n.w && n.h ? t("gen.sizeNow", { size: `${n.w}×${n.h}` }) : b.mode === "fl" && !filled(b.d, ["image"]).length ? "" : t("gen.sizeTela");
  }, "g-result"), line(b, () => (b.pf?.numbers?.side_high ? t("gen.sizeHigh") : ""), "g-note warn"));

  // sound
  const AUDIO = { multi: ["forced", "generate", "none"], replace: ["forced", "generate", "none"], fl: ["generate", "none"], t2v: ["generate", "none"] };
  // without a clip there is no 原片聲音; the choice comes back with the clip
  const mute = () => ws === "multi" && !filled(b.d, ["video", "audio"]).length && b.form.audio === "forced";
  cell("", seg(b, {
    path: "form.audio", label: t("gen.audio"), wrap: true, get: () => (mute() ? "generate" : b.form.audio),
    options: () => (modeInfo(b.mode)?.audio?.map((a) => a[0]) || AUDIO[b.mode]).filter((a) => a !== "forced" || !mute()).map((a) => [a, t(`gen.audio.${a}`)]),
  }), line(b, () => {
    const e = b.eff;
    if (mute() || (b.mode === "replace" && !hasVideo())) return "";
    if (!e || !e.audio || e.audio === b.form.audio) return "";
    return e.audio_reason || t("gen.audio.real", { name: t(`gen.audio.${e.audio}`) });
  }));

  // seed
  const mode = select(b, {
    path: "seed.mode", label: t("gen.seed.mode"), options: () => ["random", "fixed", "inc", "dec"].map((m) => [m, t(`gen.seed.${m}`)]),
    hint: () => t(`gen.seedNote.${b.get("seed.mode") || "random"}`),
  });
  const value = number(b, {
    path: "seed.value", label: t("gen.seed"), min: 0, max: 4294967295, step: 1, int: true, show: () => b.get("seed.mode") !== "random",
  });
  const dice = h("button", { type: "button", class: "btn ghost g-sq", title: t("gen.seed.dice"), "aria-label": t("gen.seed.dice") }, icon("dice", 16));
  dice.addEventListener("click", () => {
    draft.patch(ws, "seed.value", crypto.getRandomValues(new Uint32Array(1))[0], "gen");
  });
  when(b, dice, () => b.get("seed.mode") !== "random");
  cell("", h("div", { class: "g-seed" }, mode, value, dice));
  cell("full", presets(b));
}

/** Small drawing of a ratio. */
function shape(r) {
  const [w, x] = r.split(":").map(Number);
  const k = 13 / Math.max(w, x);
  return h("i", { class: "g-shape", style: { width: `${Math.max(4, Math.round(w * k))}px`, height: `${Math.max(4, Math.round(x * k))}px` } });
}

/** Sampling presets of the present mode. */
function presets(b) {
  const box = h("div", { class: "g-presets", role: "radiogroup", "aria-label": t("gen.preset") });
  const rest = h("div", { class: "g-presets" });
  const other = h("details", { class: "g-morepre" }, h("summary", null, t("gen.preset.more")), rest);
  box.append(other);
  const wrap = h("div", { class: "g-fld", "data-field": "form.preset" }, title(t("gen.preset")), box);
  const why = h("p", { class: "g-note why", hidden: true });
  const none = h("p", { class: "g-note", hidden: true }, t("gen.noCatalog"));
  let sig = "";
  let rows = [];
  let shown = "";
  b.add(() => {
    // what a first try needs comes first, what the chosen model cannot use comes last
    const rank = (p) => (p.id === "turbo8" ? 0 : p.id === "std25" ? 1 : p.id === "remake" && !b.eff?.remake ? 3 : 2);
    const list = [...presetsOf(b.mode)].sort((x, y) => rank(x) - rank(y));
    none.hidden = !!list.length;
    const lost = catalog()?.preset_loras || {};
    const missing = (p) => [].concat(p.loras || []).some((x) => lost[x] === "");
    const s = JSON.stringify(list.map((p) => [p.id, p.name, missing(p), rank(p)]));
    if (s !== sig) {
      sig = s;
      rows = list.map((p) => {
        const x = h("button", { type: "button", role: "radio", class: "g-preset", title: zh(p.name) },
          h("span", null, presetName(p.id, p.name), h("small", null, has(`gen.presetNote.${p.id}`) ? t(`gen.presetNote.${p.id}`) : zh(p.desc || ""))),
          missing(p) ? h("em", null, t("gen.preset.missing")) : p.id === "turbo8" ? h("span", { class: "badge b-mut" }, t("gen.preset.best")) : null);
        x.addEventListener("click", () => {
          draft.edit(b.ws, (set) => {
            set("form.preset", p.id);
            for (const k of ["sampler", "steps", "cfg"]) set(`form.${k}`, "");
          }, "gen");
        });
        return { x, id: p.id, main: rank(p) < 2 };
      });
      box.replaceChildren(...rows.filter((r) => r.main).map((r) => r.x), other);
      rest.replaceChildren(...rows.filter((r) => !r.main).map((r) => r.x));
      other.hidden = !rest.childElementCount;
      shown = "";
    }
    const lock = b.lock("form.preset");
    const cur = b.eff?.remake ? "remake" : b.form.preset || "turbo8";
    if (cur !== shown) { shown = cur; if (rows.some((r) => r.id === cur && !r.main)) other.open = true; }
    rows.forEach((r) => {
      const on = r.id === cur;
      r.x.classList.toggle("on", on);
      r.x.setAttribute("aria-checked", on);
      r.x.tabIndex = on ? 0 : -1;
      r.x.disabled = !!lock && !on;
    });
    why.textContent = lock;
    why.hidden = !lock;
  });
  box.addEventListener("keydown", (e) => {
    const dir = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 }[e.key];
    if (!dir) return;
    e.preventDefault();
    const live = rows.filter((r) => !r.x.disabled && r.x.getClientRects().length);
    const to = live[(live.findIndex((r) => r.x === document.activeElement) + dir + live.length) % live.length];
    to?.x.focus();
    to?.x.click();
  });
  wrap.append(none, why, line(b, () => {
    const e = b.eff;
    const want = b.form.preset || "turbo8";
    if (!e || !e.preset || e.preset === want) return "";
    return t("gen.preset.real", { name: presetName(e.preset, e.preset_name), n: b.pf.numbers.steps || "?" });
  }, "g-note warn"), line(b, () => {
    const f = b.form;
    return (f.shift_v !== "" || f.shift_a !== "") && !b.eff?.remake ? t("gen.preset.shiftStays") : "";
  }));
  return wrap;
}

/** First and last frame of mode fl. */
export function frames(b) {
  const pick = (path, label) => {
    const img = h("img", { alt: "" });
    const s = select(b, {
      path, label,
      options: () => {
        const list = filled(b.d, ["image"]).map((k) => [cardNo(k), `${cardLabel(k)}  ${b.d.cards[k].name}`]);
        const n = b.get(path);
        if (n && !list.some((x) => x[0] === n)) list.unshift([n, t("gen.frame.empty", { card: cardLabel(`image:${n}`) })]);
        return [[0, t("gen.frame.none")], ...list];
      },
    });
    const box = h("div", { class: "g-frame" }, h("div", { class: "g-framepic" }, img, icon("image", 18)), s);
    b.add(() => {
      const c = b.d.cards[`image:${b.get(path)}`];
      const src = c ? `/api/thumbs/${c.file.src}/${c.file.path.split("/").map(encodeURIComponent).join("/")}?w=160` : "";
      if (img.getAttribute("src") !== src) { if (src) img.src = src; else img.removeAttribute("src"); }
      img.hidden = !src;
    });
    return box;
  };
  const swap = h("button", { type: "button", class: "btn ghost mini" }, icon("swap", 14), h("span", null, t("gen.frame.swap")));
  swap.addEventListener("click", () => {
    const { first, last } = b.form;
    draft.edit(b.ws, (set) => { set("form.first", last); set("form.last", first); }, "gen");
  });
  const state = () => {
    const { first, last } = b.form;
    return !first && !last ? "none" : first === last ? "loop" : !last ? "first" : !first ? "last" : "both";
  };
  const box = h("div", { class: "g-frames" }, title(t("gen.frame.title"), swap), pick("form.first", t("gen.first")), pick("form.last", t("gen.last")),
    line(b, () => (filled(b.d, ["image"]).length || state() === "none" ? `${t(`gen.fl.${state()}`)} · ${t(`gen.flNote.${state()}`)}` : ""), "g-result"));
  const spare = () => {
    const { first, last } = b.form;
    const free = filled(b.d, ["image"]).filter((k) => ![first, last].includes(cardNo(k)));
    return first && !last && free.length ? t("gen.frame.unused", { card: cardLabel(free[0]) }) : "";
  };
  box.append(line(b, spare));
  return when(b, box, () => b.mode === "fl");
}

// ---- 長片分窗口 ------------------------------------------------------------------------------------------------

const GRID = Array.from({ length: 42 }, (_, i) => 39 + 17 * i);

function windows(box, b) {
  const whole = () => b.ws === "md" && b.form.md?.render === "whole";
  const on = () => b.form.window.on || whole();
  const outer = box;
  const sum = h("summary", null, t("gen.window.title"));
  const fold = h("details", { class: "g-winfold" }, sum);
  box = h("div", { class: "g-stack" });
  fold.append(box);
  outer.append(fold);
  let was = null;
  b.add(() => {                              // closed while the clip is short enough for one pass
    const need = on() || (b.pf?.issues || []).some((i) => i.code === "long_pass");
    if (need !== was) { was = need; fold.open = need; }
  });
  box.append(toggle(b, {
    path: "form.window.on", label: t("gen.window.on"), forced: () => (whole() ? true : undefined),
    reason: () => (whole() ? t("gen.lock.whole") : ""), hint: () => (on() ? t("gen.window.effects") : t("gen.window.what")),
  }));
  const more = h("div", { class: "g-stack" },
    grid(
      select(b, {
        path: "form.window.frames", label: t("gen.window.frames"),
        options: () => (range("form.window.frames", {}).values || GRID).map((n) => [n, `${n} (${sec(n / 24, 1)})`]),
      }),
      number(b, { path: "form.window.overlap", label: t("gen.window.overlap"), min: 0, max: 400, step: 1, int: true })),
    select(b, {
      path: "form.window.blend", label: t("gen.window.blend"),
      get: () => (b.lock("form.window.blend") ? b.eff.blend : b.form.window.blend),
      options: () => ["warmup", "pin", "auto"].map((x) => [x, t(`gen.blend.${x}`)]),
      hint: () => t(`gen.blendNote.${b.form.window.blend}`),
    }));
  when(b, more, on);
  const table = h("div", { class: "g-wins" });
  let sig = "";
  b.add(() => {
    const n = b.pf?.numbers;
    const list = n?.windowed ? n.windows : [];
    const s = JSON.stringify([on(), list, n?.frames]);
    if (s === sig) return;
    sig = s;
    table.hidden = !on() || !n;
    if (table.hidden) return;
    table.replaceChildren(list.length
      ? h("details", { open: list.length <= 6 }, h("summary", null, t("gen.window.count", { n: list.length })), tableOf(list))
      : h("p", { class: "g-note" }, t("gen.window.notNow", { n: b.form.window.frames })));
  });
  box.append(more, table);
}

function tableOf(list) {
  return h("table", { class: "g-table" },
    h("thead", null, h("tr", null, ...["gen.win.no", "gen.win.range", "gen.win.adds"].map((k) => h("th", { scope: "col" }, t(k))))),
    h("tbody", null, ...list.map((w, i) => h("tr", null, h("td", null, String(i + 1)),
      h("td", null, `${num(w.start / 24)}–${num(w.end / 24)}`), h("td", null, `${num(w.new_start / 24)}–${sec(w.new_end / 24)}`)))));
}

// ---- 採樣 ---------------------------------------------------------------------------------------------------------

function sampling(box, b) {
  const p = () => presetOf(b.mode, b.eff?.preset || b.form.preset);
  const shift = (i) => String(p()?.shift || "").split("/")[i] || (i ? "3" : "12");
  const name = (id) => zh((catalog()?.samplers || []).find((s) => s[0] === id)?.[1] || id);
  if (["multi", "replace", "fl", "t2v"].includes(b.ws)) {     // elsewhere the whole panel is folded already
    const KEY = `${LS}samplingOpen`;
    let open = false;
    try { open = localStorage.getItem(KEY) === "1"; } catch { /* private window */ }
    const outer = box;
    box = h("div", { class: "g-stack" });
    const fold = h("details", { class: "g-winfold", open }, h("summary", null, t("gen.sampling.more")), box);
    fold.addEventListener("toggle", () => { try { localStorage.setItem(KEY, fold.open ? "1" : ""); } catch { /* private window */ } });
    outer.append(h("p", { class: "g-note" }, t("gen.sampling.first")), fold);
  }
  box.append(
    h("p", { class: "g-note" }, t("gen.blankNote")),
    select(b, {
      path: "form.sampler", label: t("gen.sampler"),
      options: () => [["", p()?.sampler ? t("gen.sampler.preset", { name: name(p().sampler) }) : t("gen.sampler.auto")], ...(catalog()?.samplers || []).map(([id, label]) => [id, zh(label)])],
      hint: () => (b.form.sampler === "piflow" ? t("gen.sampler.piflow") : b.form.sampler === "res_2s" ? t("gen.sampler.res2") : ""),
    }),
    grid(
      number(b, { path: "form.steps", label: t("gen.stepsLabel"), min: 1, max: 200, step: 1, int: true, blank: true, placeholder: () => (presetSteps(p()) ? String(presetSteps(p())) : t("gen.auto")) }),
      number(b, { path: "form.cfg", label: "CFG", min: 1, max: 20, step: 0.1, blank: true, free: true, placeholder: () => (p()?.cfg != null ? num(p().cfg) : t("gen.auto")) })),
    line(b, () => (Number(b.form.cfg) > 1 ? (b.pf?.numbers?.windowed ? t("gen.cfg.windows") : t("gen.cfg.slow")) : ""), "g-note warn"),
    grid(
      number(b, { path: "form.shift_v", label: t("gen.shiftV"), min: 0.1, max: 100, step: 0.5, blank: true, free: true, placeholder: () => shift(0) }),
      number(b, { path: "form.shift_a", label: t("gen.shiftA"), min: 0.1, max: 100, step: 0.5, blank: true, free: true, placeholder: () => shift(1) })),
    seg(b, { path: "form.ref_size", label: t("gen.refSize"), show: () => b.ref, options: () => [["match", t("gen.refSize.match")], ["max", t("gen.refSize.max")]], hint: () => t("gen.refSize.note") }),
    seg(b, { path: "form.engine.vae_dec", label: t("gen.vaeDec"), options: () => ["auto", "int8", "int4"].map((x) => [x, t(`gen.vaeDec.${x}`)]), hint: () => t("gen.vaeDec.note") }),
    toggle(b, { path: "form.release_vram", label: t("gen.release"), hint: () => t("gen.release.note") }));
}

// ---- 輸出 ---------------------------------------------------------------------------------------------------------

function output(box, b) {
  const forced = () => b.eff?.save === true && (!!b.lock("form.output.save") || (b.ws === "md" && b.form.md?.render === "blocks") || b.ws === "pack");
  box.append(
    toggle(b, {
      path: "form.output.save", label: t("gen.save"), forced: () => (forced() ? true : undefined),
      reason: () => (forced() ? t("gen.lock.save") : ""), hint: () => (b.form.output.save ? "" : t("gen.save.off")),
    }),
    text(b, { path: "form.output.prefix", label: t("gen.prefix"), max: 200, fallback: "EasyH3_TelaStudio/video", hint: () => t("gen.prefix.note") }),
    line(b, () => (b.pf?.output?.example ? t("gen.prefix.example", { path: b.pf.output.example }) : ""), "g-result g-path"),
    number(b, { path: "form.output.crf", label: t("gen.crf"), min: 0, max: 51, step: 1, int: true, hint: () => t("gen.crf.note") }),
    toggle(b, {
      path: "form.output.compare", label: t("gen.compare"), show: () => b.ref, calm: true,
      reason: () => (!(b.form.output.save || forced()) ? t("gen.compare.save") : !b.d.cards["video:1"] && b.ws !== "pack" ? t("gen.compare.video") : ""),
      hint: () => t("gen.compare.note"),
    }),
    toggle(b, {
      path: "prefs.preview", label: t("gen.live.switch"), hint: () => t("gen.live.switchNote"),
      get: () => store.get("settings")?.prefs?.preview !== false,
      set: (v) => setSetting("prefs", { ...(store.get("settings")?.prefs || {}), preview: v }),
    }));
}

// ---- 面部處理 -------------------------------------------------------------------------------------------------------

function face(box, b) {
  const cant = () => {
    const w = catalog()?.white;
    return w ? zh(w) : "";
  };
  const white = () => b.form.face.mode === "white";
  const m = () => catalog()?.mask || {};
  const vid = h("video", { playsinline: true, loop: true, class: "g-white" });
  vid.muted = true;
  const clip = h("figure", { class: "g-whitebox", hidden: true }, vid, h("figcaption", null, t("gen.face.clip")));
  box.append(title(t("gen.face.title")), seg(b, {
    path: "form.face.mode", label: t("gen.face.title"), bare: true,
    options: () => [["off", t("gen.face.off")], ["white", t("gen.face.white"), cant()]],
    hint: () => cant() || (white() && b.form.inpaint.on ? t("gen.face.inpaint") : t(white() ? "gen.face.whiteNote" : "gen.face.offNote")),
  }));
  const more = h("div", { class: "g-stack" },
    seg(b, { path: "form.face.region", label: t("gen.face.region"), options: () => [["head", t("gen.face.head")], ["face", t("gen.face.face")]], hint: () => t(`gen.face.${b.form.face.region}Note`) }),
    seg(b, { path: "form.face.depth", label: t("gen.face.depth"), options: () => [1, 2, 3, 4, 5, 6].map((n) => [n, String(n)]), hint: () => t("gen.face.depthNote") }),
    h("details", null, h("summary", null, t("gen.face.more")), grid(
      number(b, { path: "form.face.mask", label: t("gen.face.mask"), min: m().min ?? 60, max: m().max ?? 300, step: 5, int: true, hint: () => t("gen.face.maskNote") }),
      number(b, { path: "form.face.up", label: t("gen.face.up"), min: m().up_min ?? -50, max: m().up_max ?? 50, step: 1, int: true, hint: () => t("gen.face.upNote") }))),
    clip);
  box.append(when(b, more, white));
  let src = "";
  b.add(() => {
    box.hidden = !b.ref;
    // the clip of the running job, or of the newest result that had one
    const row = jobsOf(b.ws).filter((r) => r.progress?.white).sort((x, y) => y.created - x.created)[0];
    const file = white() && b.ref ? row?.progress.white || store.get(`g.white.${b.ws}`) || null : null;
    const next = file ? refKey(file) : "";
    clip.hidden = !next;
    if (next === src) return;
    src = next;
    if (file) setVideo(vid, fileUrl(file), { prio: 4, onattach: (v) => v.play().catch(() => {}) });
    else freeVideo(vid);
  });
  return () => freeVideo(vid);
}
