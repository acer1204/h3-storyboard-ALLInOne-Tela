// 附加功能: inpainting, ControlNet, upscaling, RefMods and dials.
import { h, keyed } from "../core/dom.js";
import { t } from "../core/i18n.js";
import * as store from "../core/store.js";
import { icon } from "../core/icons.js";
import { select, number, seg, toggle, line, when, grid } from "./bind.js";
import { openRefmod } from "./refmod.js";
import { cardLabel, catalog, filled, isLocal, isRef, num, presetOf, presetSteps, zh } from "./util.js";

const fileOf = (list, name) => (list || []).find((x) => x.file === name);
const listed = (list) => (list || []).map((x) => [x.file, `${x.name}${x.mb ? ` (${num(x.mb, 0)} MB)` : ""}`]);

/** Names of the extras that are switched on and apply to the mode. */
export function activeExtras(d) {
  const f = d.form;
  const ref = isRef(f.mode);
  return [
    ref && f.inpaint.on && "inpaint", f.cn.on && "cn", f.up.mode && "up", ref && f.refmods.length && "refmods", f.dials.length && "dials",
  ].filter(Boolean);
}

export function mountAdvanced(box, { ws, b }) {
  const cat = () => catalog() || {};
  const form = () => b.form;

  function section(id, label, { show, summary, body, on }) {
    const sum = h("small");
    const dot = h("i", { class: "g-dot" });
    const d = h("details", { class: "g-extra", "data-extra": id }, h("summary", null, dot, h("b", null, label), sum), h("div", { class: "g-stack" }, ...body));
    b.add(() => {
      d.hidden = show ? !show() : false;
      const x = on();
      dot.classList.toggle("on", !!x);
      const s = x ? summary() : t(`gen.extra.${id}`);
      if (sum.textContent !== s) sum.textContent = s;
    });
    box.append(d);
  }
  const missing = (list, folder) => (catalog() && !(list || []).length ? t("gen.x.noFile", { folder }) : "");
  const cards = (skip) => filled(b.d, ["image", "video"]).filter((k) => !skip(k)).map((k) => [k, `${cardLabel(k)}  ${b.d.cards[k].name}`]);

  // ---- inpaint
  const inp = () => form().inpaint;
  section("inpaint", t("gen.inp.title"), {
    show: () => b.ref, on: () => inp().on,
    summary: () => (inp().mask ? `${cardLabel(inp().mask)} · ${num(inp().denoise)}` : t("gen.inp.noMask")),
    body: [
      toggle(b, { path: "form.inpaint.on", label: t("gen.inp.on"), hint: () => t("gen.inp.note") }),
      when(b, h("div", { class: "g-stack" },
        select(b, {
          path: "form.inpaint.mask", label: t("gen.inp.mask"), options: () => [["", t("gen.choose")], ...cards((k) => k === "video:1")],
          hint: () => t("gen.inp.maskNote"),
        }),
        toggle(b, { path: "form.inpaint.invert", label: t("gen.inp.invert") }),
        grid(
          number(b, { path: "form.inpaint.grow", label: t("gen.inp.grow"), min: 0, max: 256, step: 1, int: true }),
          number(b, { path: "form.inpaint.feather", label: t("gen.inp.feather"), min: 0, max: 256, step: 1, int: true })),
        number(b, { path: "form.inpaint.denoise", label: t("gen.inp.denoise"), min: 0.05, max: 1, step: 0.05, free: true }),
        toggle(b, { path: "form.inpaint.facefix", label: t("gen.inp.facefix"), hint: () => t("gen.inp.facefixNote") }),
        line(b, () => (form().cn.on ? t("gen.inp.withCn") : ""), "g-note why")), () => inp().on),
    ],
  });

  // ---- ControlNet
  const cn = () => form().cn;
  const noCn = () => (cn().on ? "" : missing(cat().controlnets, "models/model_patches"));
  section("cn", "ControlNet", {
    on: () => cn().on,
    summary: () => [fileOf(cat().controlnets, cn().file)?.name, cn().src === "edges" ? t("gen.cn.edges") : cardLabel(cn().src), num(cn().strength)].filter(Boolean).join(" · "),
    body: [
      toggle(b, {
        path: "form.cn.on", label: t("gen.cn.on"), reason: noCn, hint: () => t("gen.cn.what"),
        set: (v) => { b.set("form.cn.on", v); if (v && !cn().file && cat().controlnets?.[0]) b.set("form.cn.file", cat().controlnets[0].file); },
      }),
      when(b, h("div", { class: "g-stack" },
        select(b, { path: "form.cn.file", label: t("gen.x.model"), options: () => listed(cat().controlnets) }),
        select(b, {
          path: "form.cn.src", label: t("gen.cn.src"),
          options: () => [["edges", t("gen.cn.edgesLong"), b.d.cards["video:1"] ? "" : t("gen.cn.needsVideo")], ...cards((k) => k === "video:1" && b.mode === "replace")],
          hint: () => (cn().src === "video:1" ? t("gen.cn.video1") : cn().src === "edges" ? t("gen.cn.edgesNote") : t("gen.cn.mapNote")),
        }),
        number(b, { path: "form.cn.strength", label: t("gen.x.strength"), min: 0, max: 3, step: 0.05, free: true }),
        grid(
          number(b, { path: "form.cn.start", label: t("gen.cn.start"), min: 0, max: 1, step: 0.05, free: true }),
          number(b, { path: "form.cn.end", label: t("gen.cn.end"), min: 0, max: 1, step: 0.05, free: true })),
        line(b, () => (Number(cn().start) >= Number(cn().end) ? t("gen.cn.order") : ""), "g-note why"),
        line(b, () => (b.pf?.numbers?.windowed ? t("gen.cn.windows") : ""), "g-note why")), () => cn().on),
    ],
  });

  // ---- upscaling
  const up = () => form().up;
  const relay = () => up().pixel.startsWith("relayvsr");
  section("up", t("gen.up.title"), {
    on: () => up().mode,
    summary: () => (up().mode === "latent" ? `latent × ${num(up().scale)} · ${t(`gen.up.${up().how}`)}` : zh(cat().upscaler_names?.[up().pixel] || up().pixel)),
    body: [
      seg(b, {
        path: "form.up.mode", label: t("gen.up.title"), wrap: true,
        set: (v) => { b.set("form.up.mode", v); if (v === "latent" && !up().file && cat().latent_upscalers?.[0]) b.set("form.up.file", cat().latent_upscalers[0].file); },
        options: () => [["", t("gen.up.none")],
          ["latent", t("gen.up.latent"), b.eff?.remake ? t("gen.up.remake") : missing(cat().latent_upscalers, "models/latent_upscale_models")],
          ["pixel", t("gen.up.pixel")]],
        hint: () => (up().mode === "" && missing(cat().latent_upscalers, "models/latent_upscale_models")) || t(up().mode ? `gen.up.${up().mode}Note` : "gen.up.noneNote"),
      }),
      when(b, h("div", { class: "g-stack" },
        select(b, { path: "form.up.file", label: t("gen.x.model"), options: () => listed(cat().latent_upscalers) }),
        grid(
          number(b, { path: "form.up.scale", label: t("gen.up.scale"), min: 1, max: 4, step: 0.25, free: true }),
          select(b, { path: "form.up.how", label: t("gen.up.how"), options: () => ["split", "refine", "plain"].map((x) => [x, t(`gen.up.${x}`)]) })),
        when(b, grid(
          number(b, { path: "form.up.s1", label: t("gen.up.s1"), min: 1, max: 200, step: 1, int: true, blank: true, placeholder: () => String(presetSteps(presetOf(b.mode, b.eff?.preset || form().preset)) || t("gen.auto")) }),
          number(b, { path: "form.up.s2", label: t("gen.up.s2"), min: 1, max: 50, step: 1, int: true })), () => up().how === "split"),
        line(b, () => (up().how === "split" ? t("gen.up.splitNote") : "")),
        number(b, { path: "form.up.denoise", label: t("gen.inp.denoise"), min: 0.05, max: 1, step: 0.05, free: true, show: () => up().how === "refine" })),
      () => up().mode === "latent"),
      when(b, h("div", { class: "g-stack" },
        select(b, {
          path: "form.up.pixel", label: t("gen.x.model"),
          options: () => Object.entries(cat().upscaler_names || {}).map(([k, n]) => [k, zh(n), cat().upscalers?.[k] === false ? t("gen.x.lost") : ""]),
          hint: () => (Object.values(cat().upscalers || {}).includes(false) ? t("gen.up.lostNote") : ""),
        }),
        when(b, grid(
          number(b, { path: "form.up.detail", label: t("gen.up.detail"), min: 0, max: 1, step: 0.05, free: true, blank: true, placeholder: () => t("gen.auto") }),
          number(b, { path: "form.up.interval", label: t("gen.up.interval"), min: 1, max: 120, step: 1, int: true, blank: true, placeholder: () => t("gen.auto") })), relay),
        when(b, grid(
          select(b, { path: "form.up.cfix", label: t("gen.up.cfix"), options: () => ["lab", "wavelet", "adain", "off"].map((x) => [x, x === "off" ? t("gen.off") : x]) }),
          select(b, { path: "form.up.tile", label: t("gen.up.tile"), options: () => [[0, t("gen.up.noTile")], ...Array.from({ length: 29 }, (_, i) => 256 + 64 * i).map((n) => [n, String(n)])] })), () => !relay())),
      () => up().mode === "pixel"),
    ],
  });

  // ---- lists: RefMod and dial
  function fileList(kind, { files, fields, make }) {
    const rows = h("div", { class: "g-stack" });
    const path = `form.${kind}`;
    const get = () => form()[kind];
    const put = (list) => b.set(path, list);
    b.add(() => {
      const list = get();
      const seen = {};
      const items = list.map((x, i) => { seen[x.file] = (seen[x.file] || 0) + 1; return { x, i, key: `${x.file}#${seen[x.file]}` }; });
      keyed(rows, items, (r) => r.key, (r) => {
        const row = h("div", { class: "g-xrow" });
        const name = h("b", { class: "g-name" });
        const del = h("button", { type: "button", class: "btn ghost mini g-sq", "aria-label": t("gen.menu.remove") }, icon("close", 13));
        del.addEventListener("click", () => put(get().filter((_, i) => i !== row.i)));
        const inputs = fields.map((f) => {
          const inEl = f.type === "check" ? h("input", { type: "checkbox" }) : h("input", { class: "inp", type: "number", min: f.min, max: f.max, step: f.step, inputmode: "decimal" });
          inEl.setAttribute("aria-label", f.label);
          inEl.addEventListener("change", () => {
            let v = f.type === "check" ? inEl.checked : Number(inEl.value);
            if (f.type !== "check") {
              if (inEl.value.trim() === "" || !Number.isFinite(v)) v = f.def;
              v = Math.min(f.max, Math.max(f.min, f.int ? Math.round(v) : v));
              inEl.value = v;
            }
            put(get().map((x, i) => (i === row.i ? { ...x, [f.key]: v } : x)));
          });
          return { f, inEl };
        });
        row.append(h("div", { class: "g-ahead" }, name, del), h("div", { class: "g-xfields" }, ...inputs.map(({ f, inEl }) => h("label", { class: f.type === "check" ? "g-check" : "g-tlnum" },
          f.type === "check" ? inEl : h("span", null, f.label), f.type === "check" ? h("span", null, f.label) : inEl))));
        row.fill = (x) => {
          const hit = fileOf(files(), x.file);
          name.textContent = hit?.name || x.name || x.file;
          row.classList.toggle("bad", !hit && !!catalog());
          name.title = hit ? x.file : t("gen.x.gone", { file: x.file });
          for (const { f, inEl } of inputs) {
            if (f.type === "check") inEl.checked = !!x[f.key];
            else if (document.activeElement !== inEl && inEl.value !== String(x[f.key])) inEl.value = x[f.key];
          }
        };
        return row;
      }, (row, r) => { row.i = r.i; row.dataset.field = `${path}.${r.i}`; row.fill(r.x); });
    });
    const add = select(b, {
      path, label: t("gen.x.add"), get: () => "",
      set: (v) => { const hit = fileOf(files(), v); if (hit) put([...get(), make(hit)]); },
      options: () => [["", files()?.length ? t("gen.x.addPick") : t("gen.x.empty")], ...listed(files())],
    });
    return [rows, add];
  }

  const bake = h("button", { type: "button", class: "btn ghost mini" }, icon("magic", 14), h("span", null, t("gen.rm.make")));
  bake.addEventListener("click", () => openRefmod(ws));
  const bakeWhy = h("p", { class: "g-note", hidden: true });
  b.add(() => {
    const why = !store.get("about") ? "" : !isLocal() ? t("gen.rm.local") : !filled(b.d, ["image"]).length ? t("gen.rm.needPicture") : "";
    bake.disabled = !!why || !store.get("about");
    bakeWhy.textContent = why;
    bakeWhy.hidden = !why;
  });
  section("refmods", "RefMod", {
    show: () => b.ref, on: () => form().refmods.length,
    summary: () => t("gen.x.count", { n: form().refmods.length }),
    body: [
      h("p", { class: "g-note" }, t("gen.rm.note")),
      ...fileList("refmods", {
        files: () => cat().refmods,
        make: (x) => ({ file: x.file, name: x.name, strength: 1, copies: 1 }),
        fields: [{ key: "strength", label: t("gen.x.strength"), min: 0, max: 1, step: 0.05, def: 1 }, { key: "copies", label: t("gen.rm.copies"), min: 1, max: 10, step: 1, def: 1, int: true }],
      }),
      line(b, () => missing(cat().refmods, "models/refmods")),
      h("div", { class: "g-btns" }, bake), bakeWhy,
    ],
  });
  section("dials", "Dial", {
    on: () => form().dials.length, summary: () => t("gen.x.count", { n: form().dials.length }),
    body: [
      h("p", { class: "g-note" }, t("gen.dial.note")),
      ...fileList("dials", {
        files: () => cat().dials,
        make: (x) => ({ file: x.file, strength: 1, hold: false }),
        fields: [{ key: "strength", label: t("gen.x.strength"), min: -5, max: 5, step: 0.1, def: 1 }, { key: "hold", label: t("gen.dial.hold"), type: "check" }],
      }),
      line(b, () => missing(cat().dials, "models/dials")),
    ],
  });
  return () => {};
}
