// Light, dark or like the system; stored per device.
import { h } from "../core/dom.js";
import { icon } from "../core/icons.js";
import { t } from "../core/i18n.js";
import * as store from "../core/store.js";
import * as local from "./local.js";

export const THEMES = ["auto", "light", "dark"];
const ICONS = { auto: "auto", light: "sun", dark: "moon" };

export const getTheme = () => (THEMES.includes(local.get("theme")) ? local.get("theme") : "auto");

export function setTheme(value) {
  if (value === "light" || value === "dark") {
    document.documentElement.dataset.theme = value;
    local.set("theme", value);
  } else {
    delete document.documentElement.dataset.theme;
    local.set("theme", null);
  }
  store.set("theme", value);
}

/** Three-way switch; withText adds the names. */
export function themeSwitch(withText = false) {
  const el = h("div", { class: "seg sh-theme", role: "radiogroup", "aria-label": t("shell.theme") });
  const paint = () => {
    el.replaceChildren(...THEMES.map((id) => h("button", {
      type: "button", role: "radio", "aria-checked": getTheme() === id ? "true" : "false",
      title: t(`shell.theme.${id}`), "aria-label": t(`shell.theme.${id}`),
      onclick: () => { setTheme(id); el.querySelector("[aria-checked=true]")?.focus(); },
    }, icon(ICONS[id], 15), withText && t(`shell.theme.${id}`))));
  };
  paint();
  const off = store.on("theme", () => (el.isConnected ? paint() : off()));
  return el;
}
