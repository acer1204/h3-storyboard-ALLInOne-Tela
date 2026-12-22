// Values of this device only (localStorage, prefix "h3tela."). Never throws.
import { t } from "../core/i18n.js";

export function get(key) {
  try { return localStorage.getItem(`h3tela.${key}`); } catch { return null; }
}

export function set(key, value) {
  try {
    if (value === null || value === undefined || value === "") localStorage.removeItem(`h3tela.${key}`);
    else localStorage.setItem(`h3tela.${key}`, String(value));
  } catch { /* storage full or switched off */ }
}

/** Why a control is locked in this browser: opened from elsewhere, or switched off in config.json. */
export function lockedWhy() {
  const here = /^(localhost|127\.\d+\.\d+\.\d+|\[::1\])$/.test(location.hostname);
  return t(here ? "shell.why.lockedHere" : "shell.why.local");
}
