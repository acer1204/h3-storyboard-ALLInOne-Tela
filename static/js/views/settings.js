// Settings: this device, shared preferences, services and config.json, skills, disk space.
import { h, clear, fmtBytes } from "../core/dom.js";
import { icon } from "../core/icons.js";
import { t } from "../core/i18n.js";
import { s2t } from "../core/s2t.js";
import { go } from "../core/router.js";
import * as api from "../core/api.js";
import * as store from "../core/store.js";
import * as events from "../core/events.js";
import { loadSettings, setSetting } from "../core/settings.js";
import { ask, busy, emptyState, toast } from "../core/ui.js";
import { themeSwitch } from "../shell/theme.js";
import { lockedWhy } from "../shell/local.js";

const TABS = ["general", "service", "skills", "space"];
const panel = (title, text, ...content) => h("section", { class: "panel" }, h("h2", null, title), text && h("p", { class: "ph" }, text), content);
const isLocal = () => !!store.get("about")?.local;
const lockNote = () => h("div", { class: "sh-note" }, icon("lock", 16), h("span", null, lockedWhy()));

// ---------------------------------------------------------------- general

function tabGeneral(el) {
  const prefs = () => ({ preview: true, translate: true, ...(store.get("settings")?.prefs || {}) });
  const pref = (key) => h("input", { type: "checkbox", onchange: (e) => setSetting("prefs", { ...prefs(), [key]: e.target.checked }) });
  const preview = pref("preview"), translate = pref("translate");
  const noteBox = h("div", { class: "sh-rows" });
  const paint = () => { preview.checked = prefs().preview; translate.checked = prefs().translate; };
  const off = store.on("settings", paint);
  paint();
  import("../records/notify.js").then((m) => {
    const now = m.notifyPrefs();
    const why = m.notifyBlocked();
    const notify = h("input", { type: "checkbox", checked: now.notify && !why, disabled: !!why, onchange: async (e) => {
      const box = e.target;
      const ok = await m.setNotify(box.checked);
      if (ok === false) { box.checked = false; toast(m.notifyBlocked() || t("shell.set.notifyNo"), { kind: "warn" }); }
    } });
    const sound = h("input", { type: "checkbox", checked: now.sound, onchange: (e) => m.setSound(e.target.checked) });
    noteBox.append(h("label", { class: "switch" }, notify, t("shell.set.notify")), why ? h("p", { class: "hint" }, why) : "", h("label", { class: "switch" }, sound, t("shell.set.sound")));
  }).catch(() => { noteBox.append(h("p", { class: "hint" }, t("shell.set.notifyMissing"))); });
  const reset = h("button", { class: "btn ghost danger", type: "button", onclick: async () => {
    const r = await ask({ title: t("shell.set.reset"), body: t("shell.set.resetText"), input: { must: "RESET", label: t("shell.set.resetLabel"), placeholder: "RESET" },
      buttons: [{ id: "cancel", label: t("shell.cancel"), kind: "ghost" }, { id: "ok", label: t("shell.set.reset"), kind: "danger" }] });
    if (!r) return;
    try { await busy(reset, api.post("/api/settings/reset", { confirm: "RESET" })); await loadSettings(); toast(t("shell.set.resetDone"), { kind: "ok" }); } catch (err) { toast(err.message, { kind: "error" }); }
  } }, icon("restore", 16), t("shell.set.reset"));
  el.append(
    panel(t("shell.set.device"), t("shell.set.deviceText"), h("div", { class: "fld" }, h("span", { class: "flabel" }, t("shell.theme")), themeSwitch(true)), h("div", { class: "sh-gap" }, noteBox)),
    panel(t("shell.set.shared"), t("shell.set.sharedText"), h("div", { class: "sh-rows" },
      h("label", { class: "switch" }, preview, t("shell.set.preview")), h("p", { class: "hint", style: { marginTop: 0 } }, t("shell.set.previewText")),
      h("label", { class: "switch" }, translate, t("shell.set.translate")), h("p", { class: "hint", style: { marginTop: 0 } }, t("shell.set.translateText")))),
    panel(t("shell.set.keys"), "", h("dl", { class: "sh-kv sh-gap" }, [["Ctrl + Enter", "submit"], ["Alt + 1 - 4", "modes"], ["Esc", "esc"], ["Tab", "tab"]].map(([k, v]) => [h("dt", { class: "mono" }, k), h("dd", null, t(`shell.key.${v}`))]))),
    panel(t("shell.set.reset"), t("shell.set.resetPh"), reset));
  return off;
}

// ---------------------------------------------------------------- services and config.json

const GROUPS = [
  ["comfy", ["comfy_url"]],
  ["ai", ["llm_url", "llm_api_key", "llm_model", "llm_ctx", "llm_shares_gpu"]],
  ["folders", ["media_root", "input_root", "skills_dir", "ffmpeg", "pack_roots", "data_dir"]],
  ["net", ["bind", "port", "allowed_hosts", "local_actions"]],
  ["limits", ["max_frames", "mem_warn_gb", "gpu_free_mb", "max_upload_mb", "min_free_gb"]],
];
const SECRET = { llm_url: "llm_url_set", llm_api_key: "llm_key_set" };
const LISTS = new Set(["pack_roots", "allowed_hosts"]);
const NUMBERS = new Set(["llm_ctx", "port", "max_frames", "mem_warn_gb", "gpu_free_mb", "max_upload_mb", "min_free_gb"]);
const CHOICES = { llm_shares_gpu: ["auto", "yes", "no"], local_actions: ["auto", "true", "false"] };

/** run() -> {ok, text}; ok null = nothing is wrong, it is only not set up. */
function serviceTest(title, run) {
  const out = h("p", { class: "status", role: "status" }, t("shell.test.not"));
  const btn = h("button", { class: "btn ghost", type: "button", onclick: async () => {
    out.className = "status";
    out.textContent = t("shell.test.run");
    try {
      const { ok, text } = await busy(btn, run());
      out.className = `status ${ok === null ? "warn" : ok ? "ok" : "bad"}`;
      out.textContent = text;
    } catch (err) { out.className = "status bad"; out.textContent = err.message; }
  } }, icon("bolt", 16), title);
  return h("div", null, h("div", { class: "row" }, btn), out);
}

function tabService(el) {
  let conf = null, error = null, dead = false, models = [];
  const change = new Map();                                   // key -> new value, null = back to the default
  const inputs = {};
  const formBox = h("div");
  const testComfy = serviceTest(t("shell.test.comfy"), async () => {
    const a = await api.post("/api/comfy/test", {});
    return { ok: a.ok, text: s2t(a.message) || (a.ok ? t("shell.test.comfyOk", { version: a.version || "?", plugin: a.plugin_version || "?" }) : t("shell.st.comfyDown")) };
  });
  const testLlm = serviceTest(t("shell.test.llm"), async () => {
    const a = await api.get("/api/llm/status?fresh=1");
    models = a.models || [];
    paintModels();
    if (!a.configured) return { ok: null, text: t("shell.test.llmUnset") };
    if (!a.ok) return { ok: false, text: a.message || t("shell.test.llmDown") };
    const facts = [t("shell.test.llmOk", { model: a.model }), t("shell.test.ctx", { n: Math.round((a.n_ctx || 0) / 1024) }), t(a.vision ? "shell.test.vision" : "shell.test.noVision"), t(`shell.tier.${a.tier}`)];
    return { ok: a.tier !== "too_small", text: `${facts.join(" · ")}${models.length > 1 ? `\n${t("shell.test.models", { list: models.map((m) => m.id || m).join(", ") })}` : ""}` };
  });
  testLlm.lastChild.style.whiteSpace = "pre-line";
  const datalist = h("datalist", { id: "llm-models" });
  const paintModels = () => clear(datalist).append(...models.map((m) => h("option", { value: m.id || m })));

  const missingRoots = () => { const r = store.get("status")?.roots; return r ? ["media", "input", "ffmpeg"].filter((k) => !r[k]) : []; };
  const roots = h("div", { class: "sh-rows sh-gap" });
  const paintRoots = () => {
    clear(roots).append(...missingRoots().map((k) => h("div", { class: "sh-note warn" }, icon("warn", 16), h("span", null, t(`shell.root.${k}`)))));
  };

  const steps = h("div");
  const paintSteps = () => {
    const st = store.get("status");
    clear(steps);
    if (store.get("online") === false || !st || st.comfy.online) return;
    const list = ["open", "wait", ...(isLocal() ? ["address"] : []), "test"];
    steps.append(panel(t("shell.start.title"), "", h("ol", { class: "sh-credits" }, list.map((k) => h("li", null, t(`shell.start.${k}`))))));
  };

  const state = h("span", { class: "hint", role: "status", style: { margin: 0 } });
  const save = h("button", { class: "btn", type: "button", onclick: async () => {
    const set = Object.fromEntries(change);
    if (typeof set.bind === "string" && set.bind && !/^(127\.|localhost$|::1$)/.test(set.bind)) {
      const r = await ask({ title: t("shell.cfg.lan"), body: t("shell.cfg.lanText"), buttons: [{ id: "cancel", label: t("shell.cancel"), kind: "ghost" }, { id: "ok", label: t("shell.cfg.lanOk") }] });
      if (!r) return;
    }
    if (set.local_actions === true) {
      const r = await ask({ title: t("shell.cfg.localTrue"), body: t("shell.cfg.localTrueText"), buttons: [{ id: "cancel", label: t("shell.cancel"), kind: "ghost" }, { id: "ok", label: t("shell.cfg.localTrueOk"), kind: "danger" }] });
      if (!r) return;
    }
    try {
      const a = await busy(save, api.patch("/api/config", { set }));
      conf = a;
      change.clear();
      build();
      toast((a.restart || []).length ? t("shell.cfg.restart", { list: a.restart.map((k) => t(`shell.cfg.${k}`)).join("、") }) : t("shell.saved"), { kind: (a.restart || []).length ? "warn" : "ok", ms: (a.restart || []).length ? 0 : undefined });
    } catch (err) {
      const key = err.details?.field;                         // the server names the key of config.json
      toast(inputs[key] ? err.message.replace(`設定 ${key} `, `「${t(`shell.cfg.${key}`)}」`) : err.message, { kind: "error" });
      const f = inputs[key];
      if (f) { f.closest(".fld").classList.add("bad"); f.focus(); }
    }
  } }, icon("save", 16), t("shell.cfg.save"));
  const undo = h("button", { class: "btn ghost", type: "button", onclick: () => { change.clear(); build(); } }, t("shell.cfg.undo"));
  const count = () => {
    save.disabled = undo.disabled = !change.size;
    state.textContent = change.size ? t("shell.cfg.changes", { n: change.size }) : "";
  };

  function field(key) {
    const src = conf.sources?.[key] || "default";
    const fixed = src === "cli" || src === "env";
    const value = conf.values?.[key];
    const parse = (text) => {
      if (LISTS.has(key)) return text.split(/\r?\n/).map((x) => x.trim()).filter(Boolean);
      if (NUMBERS.has(key)) return text.trim() === "" ? null : Number(text);
      if (key === "local_actions") return { true: true, false: false }[text] ?? "auto";
      return text.trim();
    };
    const show = (v) => (LISTS.has(key) ? (v || []).join("\n") : v === null || v === undefined ? "" : String(v));
    let input;
    const secret = SECRET[key];
    if (CHOICES[key]) input = h("select", { class: "inp" }, CHOICES[key].map((v) => h("option", { value: v }, t(`shell.cfgv.${key}.${v}`))));
    else if (LISTS.has(key)) input = h("textarea", { class: "area mono", rows: 2, spellcheck: false });
    else input = h("input", { class: "inp", type: NUMBERS.has(key) ? "number" : key === "llm_api_key" ? "password" : "text", autocomplete: key === "llm_api_key" ? "new-password" : "off", spellcheck: false, list: key === "llm_model" ? "llm-models" : null });
    input.value = secret ? "" : show(value);
    input.disabled = fixed;
    if (secret) input.placeholder = t(conf[secret] ? "shell.cfg.secretSet" : "shell.cfg.secretUnset");
    else if (conf.found?.[key] && !show(value)) input.placeholder = conf.found[key];
    else if (key === "llm_model") input.placeholder = t("shell.cfg.firstModel");
    else if (key in (conf.found || {}) && !show(value)) input.placeholder = t("shell.cfg.notFound");
    input.addEventListener("input", () => {
      input.closest(".fld").classList.remove("bad");
      const v = parse(input.value);
      if (secret ? input.value === "" : JSON.stringify(v) === JSON.stringify(value)) change.delete(key); else change.set(key, v);
      count();
    });
    inputs[key] = input;
    const back = !fixed && src === "file" && h("button", { class: "btn ghost mini", type: "button", onclick: () => {
      change.set(key, null);
      input.value = "";
      input.placeholder = t("shell.cfg.willDefault");
      count();
    } }, secret ? t("shell.cfg.forget") : t("shell.cfg.default"));
    return h("div", { class: "fld" }, h("label", null, h("span", { class: "flabel" }, t(`shell.cfg.${key}`), fixed && h("span", { class: "chip" }, t(`shell.src.${src}`))), input),
      h("p", { class: "hint" }, fixed ? t("shell.cfg.fixed") : t(`shell.cfgHint.${key}`)), back && h("div", { style: { marginTop: 6 } }, back));
  }

  function build() {
    if (dead) return;
    if (!store.get("about") && !error && !conf) { clear(formBox).append(h("section", { class: "panel" }, emptyState({ kind: "loading", text: t("shell.loading") }))); return; }
    if (store.get("about") && !isLocal()) { clear(formBox).append(panel(t("shell.cfg.title"), "", h("div", { class: "sh-gap" }, lockNote()))); return; }
    if (!conf) {
      clear(formBox).append(h("section", { class: "panel" }, error ? emptyState({ kind: "error", title: t("shell.cfg.failed"), text: error.message, action: { label: t("shell.retry"), run: load } }) : emptyState({ kind: "loading", text: t("shell.loading") })));
      return;
    }
    clear(formBox).append(datalist, h("section", { class: "panel" }, h("h2", null, t("shell.cfg.title")), h("p", { class: "ph" }, t("shell.cfg.text")),
      GROUPS.map(([id, keys], i) => h("details", { class: "fold sh-cfg", open: i < 2 || (id === "folders" && missingRoots().length > 0) }, h("summary", null, h("b", null, t(`shell.cfgg.${id}`))), h("div", { class: "grid sh-wide" }, keys.map(field)))),
      h("div", { class: "row sh-gap sh-savebar" }, save, undo, state)));
    count();
  }
  async function load() {
    if (store.get("about") && !isLocal()) { build(); return; }
    try { conf = await api.get("/api/config"); error = null; } catch (err) { error = err; }
    build();
  }
  el.append(steps, panel(t("shell.test.title"), t("shell.test.text"), h("div", { class: "grid sh-wide sh-gap" }, testComfy, testLlm), roots), formBox);
  const offs = [store.on("status", () => { paintRoots(); paintSteps(); }), store.on("online", paintSteps), store.on("about", () => { paintSteps(); if (!conf) load(); })];
  paintRoots();
  paintSteps();
  build();
  load();
  const stop = () => { dead = true; offs.forEach((f) => f()); };
  stop.leave = async () => {
    if (!change.size) return true;
    const r = await ask({ title: t("shell.cfg.leave"), body: t("shell.cfg.leaveText", { n: change.size }), buttons: [{ id: "cancel", label: t("shell.cancel"), kind: "ghost" }, { id: "drop", label: t("shell.discard"), kind: "danger" }] });
    return !!r;
  };
  return stop;
}

// ---------------------------------------------------------------- skills

const SKILL_BADGE = { ok: "b-ok", changed: "b-warn", missing: "b-err", broken: "b-err", locked: "b-warn", later: "b-mut" };

function tabSkills(el) {
  let dead = false;
  const box = h("div");
  const badge = (s) => h("span", { class: `badge ${SKILL_BADGE[s] || "b-mut"}` }, t(`shell.skill.${s}`));
  const paint = (d) => {
    if (dead) return;
    const again = h("button", { class: "btn ghost mini", type: "button", disabled: !isLocal(), title: isLocal() ? null : lockedWhy(), onclick: async () => {
      try { paint(await busy(again, api.post("/api/skills/reload", {}))); toast(t("shell.skill.reloaded"), { kind: "ok" }); } catch (err) { toast(err.message, { kind: "error" }); }
    } }, icon("refresh", 14), t("shell.skill.reload"));
    const scroll = (node) => h("div", { style: { overflowX: "auto" } }, node);
    clear(box).append(
      panel(t("shell.skill.title"), t(`shell.skill.dir.${d.dir === "custom" ? "custom" : "bundled"}`),
        d.ok ? "" : h("div", { class: "sh-note bad" }, icon("error", 16), h("span", null, d.message || t("shell.skill.bad"))),
        (d.skills || []).length ? scroll(h("table", { class: "sh-table" }, h("tbody", null, d.skills.map((s) => h("tr", null,
          h("td", null, s.title || s.id, h("div", { class: "hint", style: { margin: 0 } }, [s.id, s.version, s.author].filter(Boolean).join(" · ")), (s.problems || []).map((p) => h("div", { class: "hint warn" }, typeof p === "string" ? p : p.text || ""))),
          h("td", { style: { textAlign: "right" } }, badge(s.status))))))) : emptyState({ icon: "story", title: t("shell.skill.none"), text: t("shell.skill.noneText") }),
        h("div", { class: "row sh-gap" }, again), h("p", { class: "hint" }, t("shell.skill.terms"))),
      panel(t("shell.skill.profiles"), t("shell.skill.profilesText"), scroll(h("table", { class: "sh-table" },
        h("thead", null, h("tr", null, h("th", null, t("shell.skill.use")), h("th", null, t("shell.skill.modes")), h("th", null, t("shell.skill.tokens")), h("th"))),
        h("tbody", null, (d.profiles || []).map((p) => h("tr", null, h("td", null, p.name || p.id, p.reason ? h("div", { class: "hint", style: { margin: 0 } }, p.reason) : ""), h("td", null, (p.modes || []).map((m) => t(`shell.ws.${m}`)).join("、")), h("td", { class: "num" }, p.tokens || ""), h("td", { style: { textAlign: "right" } }, badge(p.status)))))))));
  };
  const load = async () => {
    clear(box).append(h("div", { class: "panel" }, emptyState({ kind: "loading", text: t("shell.loading") })));
    try { paint(await api.get("/api/skills")); } catch (err) {
      if (!dead) clear(box).append(h("div", { class: "panel" }, emptyState({ kind: "error", title: t("shell.skill.failed"), text: err.message, action: { label: t("shell.retry"), run: load } })));
    }
  };
  el.append(box);
  load();
  return () => { dead = true; };
}

// ---------------------------------------------------------------- disk space

function tabSpace(el) {
  let dead = false, data = null;
  const box = h("div");
  el.append(box);
  const load = async () => {
    if (store.get("about") && !isLocal()) { clear(box).append(panel(t("shell.space.title"), t("shell.space.text"), h("div", { class: "sh-gap" }, lockNote()))); return; }
    if (!data) clear(box).append(h("div", { class: "panel" }, emptyState({ kind: "loading", text: t("shell.space.loading") })));
    try { data = await api.get("/api/cleanup"); } catch (err) {
      if (!dead) clear(box).append(h("div", { class: "panel" }, emptyState({ kind: "error", title: t("shell.space.failed"), text: err.message, action: { label: t("shell.retry"), run: load } })));
      return;
    }
    paint();
  };
  const activeJobs = () => data.busy || (store.get("status")?.active?.jobs || 0) > 0;
  function paint() {
    if (dead || !data) return;
    const busyNow = activeJobs();
    const again = h("button", { class: "btn ghost mini", type: "button", onclick: () => busy(again, load()) }, icon("refresh", 14), t("shell.refresh"));
    const places = data.places || [];
    clear(box).append(panel(t("shell.space.title"), t("shell.space.text"),
      busyNow ? h("div", { class: "sh-note warn" }, icon("warn", 16), h("span", null, t("shell.space.busy"))) : "",
      places.length ? h("table", { class: "sh-table sh-gap" }, h("tbody", null, places.map((p) => {
        const btn = h("button", { class: "btn ghost mini danger", type: "button", disabled: busyNow || !p.files, onclick: async () => {
          const r = await ask({ title: t("shell.space.clear"), body: t("shell.space.confirm", { name: p.label, files: p.files, size: fmtBytes(p.bytes) }),
            buttons: [{ id: "cancel", label: t("shell.cancel"), kind: "ghost" }, { id: "ok", label: t("shell.space.clear"), kind: "danger" }] });
          if (!r) return;
          try { const a = await busy(btn, api.post("/api/cleanup", { id: p.id, confirm: true }, { timeout: 180000 })); toast(t("shell.space.done", { files: a.files, size: fmtBytes(a.bytes) }), { kind: "ok" }); } catch (err) { toast(err.message, { kind: "error" }); }
          load();
        } }, icon("broom", 14), t("shell.space.clear"));
        return h("tr", null, h("td", null, p.label, h("div", { class: "hint num", style: { margin: 0 } }, t("shell.space.size", { files: p.files, size: fmtBytes(p.bytes) }))), h("td", { style: { textAlign: "right" } }, btn));
      }))) : emptyState({ icon: "folder", title: t("shell.space.none") }),
      h("div", { class: "row sh-gap" }, again, h("button", { class: "btn ghost mini", type: "button", onclick: () => go("library", "trash") }, icon("trash", 14), t("shell.space.trash")))));
  }
  let was = "";
  const offs = [store.on("status", (st) => { const now = String(st?.active?.jobs || 0); if (was && now !== was) load(); was = now; }), store.on("about", load), events.onReset(load)];
  load();
  return () => { dead = true; offs.forEach((f) => f()); };
}

// ---------------------------------------------------------------- view

export function mount(el, params) {
  let stop = null, tab = "";
  const tabs = h("div", { class: "tabs", role: "tablist" }, TABS.map((id) => h("button", { class: "tab", type: "button", role: "tab", "data-id": id, onclick: () => go("settings", id) }, t(`shell.set.tab.${id}`))));
  const body = h("div");
  el.append(h("h1", { class: "vh" }, t("shell.nav.settings")), h("p", { class: "vs" }, t("shell.set.sub")), tabs, body);
  const show = async (p) => {
    const next = TABS.includes(p.sub) ? p.sub : "general";
    if (next === tab) return;
    if (stop?.leave && !(await stop.leave())) { go("settings", tab); return; }
    stop?.();
    tab = next;
    [...tabs.children].forEach((b) => b.setAttribute("aria-selected", b.dataset.id === tab ? "true" : "false"));
    stop = { general: tabGeneral, service: tabService, skills: tabSkills, space: tabSpace }[tab](clear(body));
  };
  show(params);
  return { update: show, leave: () => (stop?.leave ? stop.leave() : true), unmount: () => stop?.() };
}
