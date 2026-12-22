// Texts by key. Each owner has one dictionary in /static/js/i18n/. They are loaded before any
// module that imports t() runs (top-level await), so t() is safe at module level.
const FILES = ["shell", "gen", "prompt", "films", "records", "experience"];
const dict = Object.create(null);
const reported = new Set();

const loaded = await Promise.allSettled(FILES.map((name) => import(`../i18n/${name}.js`)));
loaded.forEach((r, i) => {
  if (r.status === "fulfilled") Object.assign(dict, r.value.default);
  else console.warn(`i18n/${FILES[i]}.js`, r.reason);
});

export function has(key) {
  return key in dict;
}

/** t("shell.nav.jobs"), t("shell.lora.addN", {n: 3}) with "{n}" in the text. An unknown key is shown as it is. */
export function t(key, vars) {
  const text = dict[key];
  if (text === undefined) {
    if (!reported.has(key)) { reported.add(key); console.warn(`i18n: ${key}`); }
    return key;
  }
  if (!vars) return text;
  return text.replace(/\{(\w+)\}/g, (all, name) => (vars[name] === undefined || vars[name] === null ? all : String(vars[name])));
}
