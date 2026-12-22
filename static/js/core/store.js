// Small observable state shared by all views. The keys kept by the shell are listed in
// docs/ARCHITECTURE.md 9.1 (status, catalog, loras, settings, about, online, jobs, order, ...).
const values = new Map();
const listeners = new Map();

export function get(key) {
  return values.get(key);
}

/** Stores the value and calls the listeners, also when the same object was changed in place. */
export function set(key, value) {
  const old = values.get(key);
  values.set(key, value);
  for (const fn of [...(listeners.get(key) || [])]) {
    try { fn(value, old); } catch (err) { console.error(err); }
  }
}

/** update("jobs", map => { map.set(...); }) : fn may change the value in place or return a new one. */
export function update(key, fn) {
  const next = fn(values.get(key));
  set(key, next === undefined ? values.get(key) : next);
}

export function on(key, fn) {
  if (!listeners.has(key)) listeners.set(key, new Set());
  listeners.get(key).add(fn);
  return () => listeners.get(key).delete(fn);
}
