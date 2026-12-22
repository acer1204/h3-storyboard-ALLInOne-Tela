// 範本: the plugin's own templates (read at run time from the catalog) and the user's templates (shared settings).
import { h, clear, uid } from "../core/dom.js";
import { t } from "../core/i18n.js";
import { s2t } from "../core/s2t.js";
import * as store from "../core/store.js";
import { setSetting } from "../core/settings.js";
import { popover, ask, toast } from "../core/ui.js";
import { icon } from "../core/icons.js";
import { btn, lock } from "./bits.js";

const MAX = 200, MAX_TEXT = 20000;
const own = () => store.get("settings")?.templates || [];

/**
 * Opens the list next to anchor.
 * use(text) writes a chosen template, current() gives the text that "save" stores.
 */
export function openTemplates(anchor, { mode, current, use }) {
  const list = h("div", { class: "pr-tpl" });
  let close = () => {};

  const row = (name, text, extra) => {
    const b = h("button", { type: "button", class: "pr-tpl-b" }, h("b", null, name), h("span", null, s2t(text.replace(/\s+/g, " ").slice(0, 90))));
    b.addEventListener("click", () => { close(); pick(text); });
    return h("div", { class: "pr-tpl-row" }, b, extra);
  };

  async function pick(text) {
    const old = current();
    if (!old.trim() || old.trim() === text.trim()) { use(text); return; }
    const got = await ask({
      title: t("prompt.tpl.replaceTitle"), body: t("prompt.tpl.replaceText"),
      buttons: [{ id: "replace", label: t("prompt.tpl.replace"), kind: "primary" }, { id: "after", label: t("prompt.tpl.after"), kind: "ghost" }, { id: "cancel", label: t("prompt.cancel"), kind: "ghost" }],
    });
    if (got?.id === "replace") use(text);
    else if (got?.id === "after") use(`${old.trimEnd()}\n${text}`);
  }

  async function save() {
    const text = current();
    close();
    const got = await ask({
      title: t("prompt.tpl.save"), body: t("prompt.tpl.saveText"), input: { value: "", placeholder: t("prompt.tpl.name"), must: true },
      buttons: [{ id: "all", label: t("prompt.tpl.allModes"), kind: "ghost" }, { id: "ok", label: t("prompt.tpl.thisMode"), kind: "primary" }],
    });
    const name = got?.value?.trim().slice(0, 60);
    if (!name) return;
    const modes = got.id === "all" ? [] : [mode];
    const now = own(), same = now.find((x) => x.name === name && String(x.modes) === String(modes));
    if (same) {
      const sure = await ask({ title: t("prompt.tpl.exists"), body: t("prompt.tpl.existsText", { name }),
        buttons: [{ id: "cancel", label: t("prompt.cancel"), kind: "ghost" }, { id: "ok", label: t("prompt.tpl.overwrite"), kind: "primary" }] });
      if (sure?.id !== "ok") return;
    }
    const item = { id: same?.id || uid().slice(0, 16), name, text, modes };
    if (await setSetting("templates", same ? now.map((x) => (x.id === same.id ? item : x)) : [...now, item])) toast(t("prompt.tpl.saved"), { kind: "ok" });
  }

  async function remove(item) {
    const before = own();
    if (!(await setSetting("templates", before.filter((x) => x.id !== item.id)))) return;
    draw();
    toast(t("prompt.tpl.removed", { name: item.name }), { action: { label: t("prompt.undo"), run: () => {
      const now = own();
      if (!now.some((x) => x.id === item.id)) setSetting("templates", [...now, item]);
    } } });
  }

  function draw() {
    clear(list);
    const mine = own().filter((x) => !x.modes?.length || x.modes.includes(mode));
    const saveB = btn(t("prompt.tpl.save"), save, { ic: "save" });
    const text = current();
    lock(saveB, !text.trim() ? t("prompt.tpl.emptyBox") : text.length > MAX_TEXT ? t("prompt.tpl.tooLong", { n: MAX_TEXT }) : own().length >= MAX ? t("prompt.tpl.full", { n: MAX }) : "");
    list.append(h("div", { class: "pr-tpl-h" }, h("span", { class: "flabel" }, t("prompt.tpl.mine")), saveB));
    if (!mine.length) list.append(h("p", { class: "hint" }, t("prompt.tpl.none")));
    for (const item of mine) {
      list.append(row(item.name, item.text, h("button", { type: "button", class: "pr-ib", title: t("prompt.tpl.remove"), "aria-label": `${t("prompt.tpl.remove")} ${item.name}`, onclick: () => remove(item) }, icon("trash", 15))));
    }
    const catalog = store.get("catalog"), built = catalog?.catalog?.modes?.[mode]?.templates || [];
    list.append(h("div", { class: "pr-tpl-h" }, h("span", { class: "flabel" }, t("prompt.tpl.builtin"))));
    if (!built.length) list.append(h("p", { class: "hint" }, t(catalog?.catalog ? "prompt.tpl.noBuiltin" : "prompt.tpl.offline")));
    for (const [name, body] of built) list.append(row(s2t(name), body, null));
  }

  draw();
  close = popover(anchor, list);
}
