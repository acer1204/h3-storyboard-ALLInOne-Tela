// Hash routes: "#/<name>[/<second segment>][?key=value]".
import { set } from "./store.js";

const NAMES = ["gen", "story", "rfilm", "md", "packs", "jobs", "history", "library", "experience", "models", "engine", "settings", "about"];
export const GEN = ["multi", "replace", "fl", "t2v"];
const listeners = new Set();
let now = null;

const decode = (s) => { try { return decodeURIComponent(s); } catch { return s; } };

function parse(hash) {
  const [path, query = ""] = String(hash || "").replace(/^#?\/?/, "").split("?");
  let [name, sub = ""] = path.split("/").map(decode);
  const params = Object.fromEntries(new URLSearchParams(query));
  if (GEN.includes(name)) { sub = name; name = "gen"; }
  if (!NAMES.includes(name)) { name = "gen"; sub = ""; }
  if (name === "gen" && !GEN.includes(sub)) {
    let last = "";
    try { last = localStorage.getItem("h3tela.view") || ""; } catch { /* private mode */ }
    sub = GEN.includes(last) ? last : "multi";
  }
  // the second segment under every name a view may ask for
  Object.assign(params, { sub, id: sub, ...(name === "gen" ? { mode: sub, ws: sub } : {}) });
  return { name, sub, params, path: `${name}${sub ? `/${encodeURIComponent(sub)}` : ""}` };
}

/** {name, sub, params: {sub, id, (gen: mode, ws), ...query}, path} */
export function current() {
  if (!now) now = parse(location.hash);
  return now;
}

/**
 * go("jobs"), go("#/history/abc"), go("history", "abc"), go("history", {id: "abc"}), go("gen", {mode: "fl"}).
 * Other keys of an object become the query.
 */
export function go(name, params) {
  let path = String(name || "").replace(/^#?\/?/, "");
  if (typeof params === "string" || typeof params === "number") path += `/${encodeURIComponent(params)}`;
  else if (Array.isArray(params)) path += params.map((p) => `/${encodeURIComponent(p)}`).join("");
  else if (params && typeof params === "object") {
    const { id, sub, mode, ws, replace, ...rest } = params;
    const seg = id || sub || mode || ws;
    if (seg) path += `/${encodeURIComponent(seg)}`;
    const q = new URLSearchParams(Object.entries(rest).filter(([, v]) => v !== null && v !== undefined)).toString();
    if (q) path += `?${q}`;
  }
  const hash = `#/${path}`;
  if (location.hash === hash) change(true);
  else location.hash = hash;
}

/** fn(current()) after each change of the route. */
export function on(fn) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

function change(same) {
  now = parse(location.hash);
  if (now.name === "gen") { try { localStorage.setItem("h3tela.view", now.sub); } catch { /* full or private */ } }
  set("route", now);
  for (const fn of [...listeners]) { try { fn(now, same === true); } catch (err) { console.error(err); } }
}

window.addEventListener("hashchange", () => change(false));
