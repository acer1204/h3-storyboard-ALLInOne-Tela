// The tela engine inside ComfyUI: state, graphics memory, settings, download.
import { h, clear } from "../core/dom.js";
import { icon } from "../core/icons.js";
import { t } from "../core/i18n.js";
import { s2t } from "../core/s2t.js";
import * as api from "../core/api.js";
import * as events from "../core/events.js";
import * as store from "../core/store.js";
import { ask, busy, emptyState, toast } from "../core/ui.js";
import { go } from "../core/router.js";

const LOCAL_KEYS = ["path", "cache_dir", "port", "extra_args"];
const BADGE = { idle: "b-ok", parked: "b-ok", busy: "b-run", loading: "b-warn", stopped: "b-mut", missing: "b-err", unknown: "b-mut" };
const gb = (mb) => (mb / 1024).toFixed(1);

export function mount(el) {
  let data = null, error = null, dead = false;
  const statusBox = h("div"), gpuBox = h("div"), setBox = h("div"), dlBox = h("div");
  const local = () => !!store.get("about")?.local;

  const load = async () => {
    try { data = await api.get("/api/engine"); error = null; } catch (err) { error = err; }
    if (!dead) paint();
  };

  // ---- actions
  const act = async (btn, path, body) => {
    try {
      const a = await busy(btn, api.post(path, body));
      toast(a.message ? s2t(a.message) : t("shell.eng.done"), { kind: a.ok === false ? "warn" : "ok" });
      if (a.status && data) data.status = a.status;
    } catch (err) { toast(s2t(err.message), { kind: err.code === "busy" ? "warn" : "error" }); }
    if (!dead) load();
  };
  const btn = (kind, ic, label, run) => { const b = h("button", { class: `btn ${kind}`, type: "button", onclick: () => run(b) }, icon(ic, 16), label); return b; };
  const bRecheck = btn("ghost", "refresh", t("shell.eng.recheck"), (b) => act(b, "/api/engine/recheck", {}));
  const bFree = btn("", "broom", t("shell.eng.free"), (b) => act(b, "/api/engine/free", {}));
  const bComfy = btn("ghost", "engine", t("shell.eng.comfyFree"), (b) => act(b, "/api/comfy/free", {}));
  const bStop = btn("ghost danger", "stop", t("shell.eng.stop"), async (b) => {
    const running = store.get("status")?.tela?.state === "busy";
    const r = await ask({ title: t("shell.eng.stop"), body: t(running ? "shell.eng.stopBusy" : "shell.eng.stopText"),
      buttons: [{ id: "cancel", label: t("shell.cancel"), kind: "ghost" }, { id: "ok", label: t("shell.eng.stop"), kind: "danger" }] });
    if (r) act(b, "/api/engine/stop", { confirm: true });
  });
  const whyText = h("p", { class: "hint", hidden: true });

  function paintStatus() {
    const st = store.get("status");
    const tela = st?.tela || data?.status || { state: "unknown" };
    const state = st && !st.comfy.online ? "unknown" : tela.state || "unknown";
    const kv = (k, v) => v && [h("dt", null, k), h("dd", null, v)];
    clear(statusBox).append(
      h("div", { class: "row" }, h("span", { class: `badge ${BADGE[state] || "b-mut"}` }, t(`shell.tela.${state}`)), h("span", { style: { color: "var(--mut)", fontSize: "13.5px" } }, t(`shell.telaText.${st && !st.comfy.online ? "offline" : state}`))),
      tela.error ? h("div", { class: "sh-note bad sh-gap" }, icon("error", 16), h("span", null, s2t(tela.error))) : "",
      h("dl", { class: "sh-kv sh-gap" }, kv(t("shell.eng.version"), tela.version && `${tela.version}${tela.update ? `（${t("shell.eng.hasUpdate")}）` : ""}`),
        kv(t("shell.eng.source"), s2t(tela.source)), kv("ComfyUI", st && (st.comfy.online ? st.comfy.version || t("shell.st.comfyUp") : t("shell.st.comfyDown"))),
        kv(t("shell.eng.plugin"), st && (st.plugin.ok ? st.plugin.version || t("shell.eng.there") : st.comfy.online ? t("shell.eng.noPlugin") : ""))));
    const off = store.get("online") === false || !st?.comfy.online;
    const why = off ? t(store.get("online") === false ? "shell.why.server" : "shell.why.comfy") : state === "missing" ? t("shell.why.noEngine") : "";
    bFree.disabled = !!why || state === "busy" || state === "stopped";
    bStop.disabled = !!why || state === "stopped" || !local();
    bComfy.disabled = off;
    bRecheck.disabled = off;
    const lines = [why, !why && state === "busy" && t("shell.why.busy"), !why && state === "stopped" && t("shell.why.stopped"), !local() && store.get("about") && t("shell.why.stopLocal")].filter(Boolean);
    whyText.textContent = lines.join(" ");
    whyText.hidden = !lines.length;
    paintDownload(state);
  }

  function paintGpu() {
    const g = store.get("status")?.gpu;
    const gpus = data?.gpus || [];
    const part = g?.total_mb ? g.used_mb / g.total_mb : 0;
    clear(gpuBox).append(
      g?.total_mb ? h("div", { class: "sh-meter" }, h("div", { class: "row" }, h("span", null, t("shell.eng.vram")), h("span", { class: "sep" }), h("b", { class: "num" }, `${gb(g.used_mb)} / ${gb(g.total_mb)} GB`)),
        h("div", { class: "bar", role: "progressbar", "aria-label": t("shell.eng.vram"), "aria-valuemin": 0, "aria-valuemax": 100, "aria-valuenow": Math.round(part * 100) }, h("i", { style: { width: `${Math.round(part * 100)}%` } })))
        : h("p", { class: "hint" }, t("shell.eng.noGpu")),
      gpus.length ? h("ul", { class: "hint", style: { paddingLeft: "18px", marginBottom: 0 } }, gpus.map((x) => h("li", null, `${x.index}: ${x.name} · ${gb(x.mem_total)} GB`))) : "");
  }

  function paintDownload(state) {
    const job = store.get("status")?.tela?.job;
    const running = job && !["idle", "done", "error", "cancelled", "canceled", ""].includes(job.state);
    dlBox.hidden = !(running || state === "missing");
    if (dlBox.hidden) return;
    const start = h("button", { class: "btn", type: "button", disabled: !local(), onclick: async () => {
      const r = await ask({ title: t("shell.dl.title"), body: t("shell.dl.confirm"), buttons: [{ id: "cancel", label: t("shell.cancel"), kind: "ghost" }, { id: "ok", label: t("shell.dl.start") }] });
      if (r) act(start, "/api/engine/download", { build: "auto", confirm: true });
    } }, icon("download", 16), t("shell.dl.start"));
    const cancel = h("button", { class: "btn ghost", type: "button", disabled: !local(), onclick: () => act(cancel, "/api/engine/download", { cancel: true }) }, t("shell.dl.cancel"));
    const done = Number(job?.done) || 0;
    clear(dlBox).append(h("section", { class: "panel" }, h("h2", null, t("shell.dl.title")), h("p", { class: "ph" }, t("shell.dl.text")),
      running ? [h("div", { class: `bar${done ? "" : " wait"}` }, h("i", { style: { width: `${Math.round(done * 100)}%` } })), h("p", { class: "status" }, `${s2t(job.text || "")} ${done ? `${Math.round(done * 100)}%` : ""}`)] : "",
      job && ["error"].includes(job.state) ? h("p", { class: "hint bad" }, s2t(job.text || "")) : "",
      h("div", { class: "row sh-gap" }, running ? cancel : start), local() ? "" : h("p", { class: "hint" }, t("shell.why.local"))));
  }

  // ---- settings: each control saves on change and then shows what the engine has accepted
  const controls = {};
  const lastPart = h("p", { class: "status", role: "status" });
  const send = async (key, value, control) => {
    control.disabled = true;
    try {
      const a = await api.patch("/api/engine/settings", { set: { [key]: value } });
      data.settings = { ...data.settings, ...a.settings };
      lastPart.className = "status ok";
      lastPart.textContent = t("shell.eng.saved", { name: t(`shell.es.${key}`) });
      const now = data.settings[key];
      if (String(now) !== String(value)) { lastPart.className = "status warn"; lastPart.textContent = t("shell.eng.changed", { name: t(`shell.es.${key}`), value: String(now) || t("shell.auto") }); }
    } catch (err) {
      lastPart.className = "status bad";
      lastPart.textContent = `${t(`shell.es.${key}`)}：${s2t(err.message)}`;
    }
    control.disabled = false;
    paintSettings();
  };
  const field = (key, control) => {
    controls[key] = control;
    return h("div", { class: "fld" }, h("label", null, h("span", { class: "flabel" }, t(`shell.es.${key}`)), control), h("p", { class: "hint" }, t(`shell.esHint.${key}`)));
  };
  const select = (key) => { const s = h("select", { class: "inp", onchange: () => send(key, s.value, s) }); return s; };
  const text = (key, type = "text") => { const i = h("input", { class: "inp", type, autocomplete: "off", spellcheck: false, onchange: () => send(key, type === "number" ? Number(i.value) || 0 : i.value.trim(), i) }); return i; };
  const localHint = h("div", { class: "sh-note", hidden: true }, icon("lock", 15), h("span", null, t("shell.why.localFields")));
  const form = h("div", null,
    h("div", { class: "grid sh-wide" }, field("gpu", select("gpu")), field("gpu_limit", select("gpu_limit")), field("vram_budget", select("vram_budget")),
      field("preload_codecs", select("preload_codecs")), field("spark_reuse", select("spark_reuse")), field("text_quant", select("text_quant"))),
    h("details", { class: "fold sh-gap" }, h("summary", null, t("shell.eng.advanced")), localHint,
      h("div", { class: "grid sh-wide sh-gap" }, field("path", text("path")), field("cache_dir", text("cache_dir")), field("port", text("port", "number")), field("extra_args", text("extra_args")))),
    lastPart);

  function choices(key) {
    const r = data.ranges?.[key] || {};
    if (key === "gpu") return [["", t("shell.auto")], ...(data.gpus || []).map((g) => [String(g.index), `${g.index}: ${g.name}`])];
    if (key === "gpu_limit") {
      const list = [["off", t("shell.eng.noLimit")]];
      for (let v = r.max || 95; v >= (r.min || 10); v -= r.step || 5) list.push([String(v), `${v}%`]);
      return list;
    }
    if (key === "vram_budget") {
      const total = Math.max(...(data.gpus || []).map((g) => g.mem_total / 1024), 0) || 24;
      const auto = /^(\d+)mb$/.exec(data.auto_vram || "");
      const list = [["auto", auto ? t("shell.eng.autoVram", { gb: gb(Number(auto[1])) }) : t("shell.auto")], ["unlimited", t("shell.eng.noLimit")]];
      for (let v = Math.floor(total); v >= 3; v -= total > 16 ? 1 : 0.5) list.push([`${v}gb`, `${v} GB`]);
      return list;
    }
    return (r.values || ["auto", "on", "off"]).map((v) => [String(v), { auto: t("shell.auto"), on: t("shell.on"), off: t("shell.off") }[v] || String(v)]);
  }

  function paintSettings() {
    if (!data) return;
    const s = data.settings || {};
    for (const [key, c] of Object.entries(controls)) {
      if (LOCAL_KEYS.includes(key)) {
        c.disabled = !local();
        if (document.activeElement !== c) c.value = local() ? s[key] ?? "" : "";
        c.placeholder = !local() ? t("shell.why.localShort") : key === "port" ? "0" : t("shell.auto");
        continue;
      }
      const value = String(s[key] ?? "");
      const list = choices(key);
      if (!list.some(([v]) => v === value)) list.push([value, value]);
      const sign = JSON.stringify(list);
      if (c.dataset.sign !== sign) { c.dataset.sign = sign; clear(c).append(...list.map(([v, label]) => h("option", { value: v }, label))); }
      c.value = value;
    }
    localHint.hidden = local() || !store.get("about");
  }

  function paint() {
    paintStatus();
    paintGpu();
    if (data?.settings && Object.keys(data.settings).length) {
      if (!form.isConnected) clear(setBox).append(form);
      paintSettings();
    } else if (!form.isConnected || error) {
      clear(setBox).append(error ? emptyState({ kind: "error", title: t("shell.eng.failed"), text: s2t(error.message), action: { label: t("shell.retry"), run: load } })
        : data ? emptyState({ icon: "engine", title: t("shell.eng.noSettings"), text: t("shell.why.comfy") }) : emptyState({ kind: "loading", text: t("shell.loading") }));
    }
  }

  const note = (ic, key, kind = "") => h("div", { class: `sh-note ${kind}` }, icon(ic, 16), h("span", null, t(key)));
  el.append(h("h1", { class: "vh" }, t("shell.nav.engine")), h("p", { class: "vs" }, t("shell.eng.sub")),
    h("div", { class: "sh-two" },
      h("section", { class: "panel" }, h("h2", null, t("shell.eng.state")), h("div", { class: "sh-gap" }, statusBox), h("div", { class: "row sh-gap" }, bFree, bComfy, bRecheck, bStop), whyText),
      h("section", { class: "panel" }, h("h2", null, t("shell.eng.gpu")), h("div", { class: "sh-gap" }, gpuBox))),
    dlBox,
    h("section", { class: "panel" }, h("h2", null, t("shell.eng.settings")), h("p", { class: "ph" }, t("shell.eng.settingsText")), setBox),
    h("section", { class: "panel" }, h("h2", null, t("shell.eng.notes")), h("div", { class: "sh-gap" }, note("warn", "shell.eng.note.official", "warn"), note("eye", "shell.eng.note.preview"), note("info", "shell.eng.note.reload")),
      h("div", { class: "row sh-gap" }, h("button", { class: "btn ghost mini", type: "button", onclick: () => go("models", "extras") }, icon("model", 14), t("shell.eng.toExtras")))));
  let last = "";
  const offs = [
    store.on("status", (st) => {
      paintStatus();
      paintGpu();
      const now = `${st?.comfy?.online}|${st?.tela?.version}`;                 // back online or another engine: read the settings again
      if (last && now !== last) load();
      last = now;
    }),
    store.on("about", paint), store.on("online", paintStatus), events.onReset(load)];
  paint();
  load();
  return { unmount: () => { dead = true; offs.forEach((f) => f()); } };
}
