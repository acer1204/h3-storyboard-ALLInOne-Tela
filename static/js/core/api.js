// HTTP to our own server. Every failure is an ApiError whose message can be shown to the user.
import { t, has } from "./i18n.js";

export class ApiError extends Error {
  /** status 0: no answer; code is then "offline", "timeout" or "aborted". */
  constructor(status, code, message, details = {}) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.details = details || {};
  }
}

/** after(path): called when a changing request ended well; core/events.js polls at once then. */
export const hooks = { after: null };

// page limits of docs/ARCHITECTURE.md 3.3; always longer than the limit of the server
const LIMITS = [
  [/^\/api\/(video\/(strip|scrub)|assets\/(frame|from)|items\/(send|write)|packs\/[^/]+\/prepare|media\/delete|history\/(delete|clear)|trash\/)/, 180000],
  [/^\/api\/(catalog|loras|comfy\/|preflight|md\/|engine|jobs|workflow\/|llm\/|prompt\/|skills|about\/update|cleanup|drafts\/[^/]+\/apply)/, 60000],
];
const QUIET = /^\/api\/(preflight|md\/(plan|write)|prompt\/(plan|check|split_shots|brief|hans)|comfy\/(fill_preview|test)|video\/)/;

function limitFor(path) {
  for (const [re, ms] of LIMITS) if (re.test(path)) return ms;
  return 30000;
}

function errorFrom(status, data, path) {
  const e = data && typeof data === "object" ? data.error : null;
  const code = (e && e.code) || `http_${status}`;
  const own = `err.${code}`;
  const message = has(own) ? t(own) : (e && e.message) || t("shell.err.http", { status, path: path.split("?")[0] });
  return new ApiError(status, code, message, (e && e.details) || {});
}

async function call(method, path, body, opt = {}) {
  const limit = opt.timeout ?? limitFor(path);
  const ctl = new AbortController();
  let timedOut = false;
  const timer = limit ? setTimeout(() => { timedOut = true; ctl.abort(); }, limit) : 0;
  const stop = () => ctl.abort();
  if (opt.signal) {
    if (opt.signal.aborted) ctl.abort();
    else opt.signal.addEventListener("abort", stop, { once: true });
  }
  const init = { method, headers: { Accept: "application/json" }, signal: ctl.signal, cache: "no-store", credentials: "same-origin" };
  if (method !== "GET") {
    init.headers["X-H3Tela"] = "1";
    if (body instanceof Blob || body instanceof ArrayBuffer || ArrayBuffer.isView(body)) {
      init.headers["Content-Type"] = "application/octet-stream";
      init.body = body;
    } else if (method !== "DELETE" || body !== undefined) {
      init.headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(body ?? {});
    }
    if (opt.keepalive) init.keepalive = true;
  }
  try {
    const res = await fetch(path, init);
    const text = await res.text();                         // the limit also covers the body
    let data = null;
    if (text) {
      try { data = JSON.parse(text); } catch { data = null; }
    }
    if (!res.ok) throw errorFrom(res.status, data, path);
    if (text && data === null && text.trim() !== "null") throw new ApiError(res.status, "bad_answer", t("shell.err.answer"));
    if (method !== "GET" && hooks.after && !QUIET.test(path)) hooks.after(path);
    return data ?? {};
  } catch (err) {
    if (err instanceof ApiError) throw err;
    if (timedOut) throw new ApiError(0, "timeout", t("shell.err.timeout", { sec: Math.round(limit / 1000) }));
    if (ctl.signal.aborted) throw new ApiError(0, "aborted", t("shell.err.aborted"));
    throw new ApiError(0, "offline", t("shell.err.offline"));
  } finally {
    clearTimeout(timer);
    if (opt.signal) opt.signal.removeEventListener("abort", stop);
  }
}

/** opt: {timeout: ms (0 = none), signal}. Resolves to the JSON answer. */
export const get = (path, opt) => call("GET", path, undefined, opt);
export const post = (path, body, opt) => call("POST", path, body, opt);
export const put = (path, body, opt) => call("PUT", path, body, opt);
export const patch = (path, body, opt) => call("PATCH", path, body, opt);
export const del = (path, opt) => call("DELETE", path, undefined, opt);

/** Sends a File or Blob as raw body. onProgress(part 0..1, loaded, total). No time limit; use signal. */
export function upload(path, blob, { onProgress, signal } = {}) {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) { reject(new ApiError(0, "aborted", t("shell.err.aborted"))); return; }
    const xhr = new XMLHttpRequest();
    const stop = () => xhr.abort();
    const end = (fn, value) => { signal?.removeEventListener("abort", stop); fn(value); };
    xhr.open("POST", path);
    xhr.setRequestHeader("X-H3Tela", "1");
    xhr.setRequestHeader("Content-Type", "application/octet-stream");
    if (onProgress) {
      xhr.upload.onprogress = (e) => onProgress(e.total ? e.loaded / e.total : 0, e.loaded, e.total);
    }
    xhr.onload = () => {
      let data = null;
      try { data = JSON.parse(xhr.responseText); } catch { data = null; }
      if (xhr.status >= 200 && xhr.status < 300 && data) {
        if (hooks.after) hooks.after(path);
        end(resolve, data);
      } else if (xhr.status >= 200 && xhr.status < 300) {
        end(reject, new ApiError(xhr.status, "bad_answer", t("shell.err.answer")));
      } else {
        end(reject, errorFrom(xhr.status, data, path));
      }
    };
    xhr.onerror = () => end(reject, new ApiError(0, "offline", t("shell.err.upload")));
    xhr.onabort = () => end(reject, new ApiError(0, "aborted", t("shell.err.aborted")));
    signal?.addEventListener("abort", stop, { once: true });
    xhr.send(blob);
  });
}

const encodePath = (path) => String(path).split("/").map(encodeURIComponent).join("/");

/** URL of a FileRef; dl = download, name = file name of the download. "" without a file. */
export function fileUrl(ref, { dl, name } = {}) {
  if (!ref || !ref.src || !ref.path) return "";
  const q = [];
  if (dl) q.push("dl=1");
  if (name) q.push(`name=${encodeURIComponent(name)}`);
  return `/api/files/${encodeURIComponent(ref.src)}/${encodePath(ref.path)}${q.length ? `?${q.join("&")}` : ""}`;
}

/** Small jpg of a picture or video; w is raised to 160, 320 or 640. */
export function thumbUrl(ref, w = 320) {
  if (!ref || !ref.src || !ref.path) return "";
  const width = w <= 160 ? 160 : w <= 320 ? 320 : 640;
  return `/api/thumbs/${encodeURIComponent(ref.src)}/${encodePath(ref.path)}?w=${width}`;
}
