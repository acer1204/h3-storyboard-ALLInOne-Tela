// Version, release check, licences and credits.
import { h, clear } from "../core/dom.js";
import { icon } from "../core/icons.js";
import { t } from "../core/i18n.js";
import * as api from "../core/api.js";
import * as store from "../core/store.js";
import { busy, emptyState, toast } from "../core/ui.js";
import { pageVersion } from "../shell/nav.js";

const link = (url, text) => (/^https:\/\//.test(url || "") ? h("a", { href: url, target: "_blank", rel: "noopener noreferrer" }, text || url) : text || url || "");

export function mount(el) {
  const main = h("div"), upd = h("div"), skills = h("div");
  let checkError = "", known = [];

  const load = async () => {
    try { store.set("about", await api.get("/api/about")); store.update("loadErrors", (e) => { const { about: _a, ...rest } = e; return rest; }); } catch (err) { store.update("loadErrors", (e) => ({ ...e, about: err })); }
    paint();
  };
  const paint = () => {
    const a = store.get("about"), err = (store.get("loadErrors") || {}).about;
    if (!a) {
      clear(main).append(err ? emptyState({ kind: "error", title: t("shell.ab.failed"), text: err.message, action: { label: t("shell.retry"), run: load } }) : emptyState({ kind: "loading", text: t("shell.loading") }));
      clear(skills);
      return;
    }
    const kv = (k, v) => [h("dt", null, k), h("dd", null, v || "—")];
    const page = pageVersion();
    clear(main).append(h("dl", { class: "sh-kv" },
      kv(t("shell.ab.version"), h("b", null, a.version)), /^v\d/.test(page) && page !== a.version ? kv(t("shell.ab.page"), page) : "",
      a.plugin_version ? kv(t("shell.eng.plugin"), a.plugin_version) : "", a.tela_version ? kv(t("shell.ab.tela"), a.tela_version) : "",
      kv(t("shell.ab.author"), a.author), kv(t("shell.ab.repo"), link(a.repo_url)), kv(t("shell.ab.license"), a.license)));
    const list = a.skills || [];
    const more = Object.fromEntries(known.map((x) => [x.id, x]));
    clear(skills).append(list.length ? h("ul", { class: "sh-skills" }, list.map((x) => {
      const s = { ...x, ...(more[x.id] || {}) }, name = s.title || s.id;
      return h("li", null, h("b", null, name), h("div", { class: "hint" }, name !== s.id && h("span", { class: "mono" }, s.id), name !== s.id && s.version && " · ", s.version && `${t("shell.ab.version")} ${s.version}`),
        h("div", { class: "hint" }, [s.author, x.terms || s.terms].filter(Boolean).join(" · ")));
    }))
      : emptyState({ icon: "story", title: t("shell.skill.none"), text: t("shell.skill.noneText") }));
  };
  const paintUpdate = () => {
    const u = store.get("update");
    let node;
    if (checkError) node = h("p", { class: "hint bad" }, checkError);
    else if (!u) node = h("p", { class: "hint" }, t("shell.up.notYet"));
    else if (u.newer) {
      node = h("div", { class: "sh-note" }, icon("download", 16), h("div", null, h("b", null, t("shell.up.new", { version: u.latest })), h("div", { class: "hint" }, t("shell.up.newText", { date: String(u.published || "").slice(0, 10) || "—" })),
        h("div", { class: "row", style: { marginTop: 8 } }, /^https:\/\//.test(u.url || "") && h("a", { class: "btn mini", href: u.url, target: "_blank", rel: "noopener noreferrer" }, icon("external", 14), t("shell.up.open")))));
    } else node = h("p", { class: `hint${u.latest ? " ok" : ""}` }, u.latest ? t("shell.up.latest", { version: u.current }) : u.note || t("shell.up.none"));
    clear(upd).append(node);
  };
  const again = h("button", { class: "btn ghost mini", type: "button", onclick: async () => {
    checkError = "";
    try { store.set("update", await busy(again, api.get("/api/about/update?fresh=1"))); } catch (err) { checkError = t("shell.up.failed", { text: err.message }); toast(checkError, { kind: "error" }); }
    paintUpdate();
  } }, icon("refresh", 14), t("shell.up.check"));

  el.append(h("h1", { class: "vh" }, t("shell.nav.about")), h("p", { class: "vs" }, t("shell.ab.sub")),
    h("section", { class: "panel" }, h("h2", { style: { marginBottom: 14 } }, "H3 Storyboard Tela"), main),
    h("section", { class: "panel" }, h("h2", null, t("shell.up.title")), h("p", { class: "ph" }, t("shell.up.text")), upd, h("div", { class: "row sh-gap" }, again)),
    h("section", { class: "panel" }, h("h2", null, "FeiHou Skills"), h("p", { class: "ph" }, t("shell.ab.skillsText")), skills),
    h("section", { class: "panel" }, h("h2", null, t("shell.ab.credits")), h("ul", { class: "sh-credits" }, ["ref", "plugin", "skills", "model"].map((k) => h("li", null, t(`shell.credit.${k}`))))));
  const offs = [store.on("about", paint), store.on("loadErrors", paint), store.on("update", paintUpdate)];
  paint();
  paintUpdate();
  if (!store.get("about")) load();
  // /api/about names only the folders; titles and versions come from the skill list
  api.get("/api/skills").then((r) => { known = r.skills || []; paint(); }).catch(() => { /* the ids stay */ });
  return { unmount: () => offs.forEach((f) => f()) };
}
