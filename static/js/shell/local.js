// Values of this device only (localStorage, prefix "h3tela."). Never throws.
export function get(key) {
  try { return localStorage.getItem(`h3tela.${key}`); } catch { return null; }
}

export function set(key, value) {
  try {
    if (value === null || value === undefined || value === "") localStorage.removeItem(`h3tela.${key}`);
    else localStorage.setItem(`h3tela.${key}`, String(value));
  } catch { /* storage full or switched off */ }
}
