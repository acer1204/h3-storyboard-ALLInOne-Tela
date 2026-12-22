// Prompt editor: a real <textarea> above a coloured copy of its text, with "@" completion.
import { h, clear, uid } from "../core/dom.js";
import { t } from "../core/i18n.js";
import { s2t } from "../core/s2t.js";
import { thumbUrl } from "../core/api.js";
import { icon } from "../core/icons.js";
import { tokens, tagOf, parseQuery, KINDS } from "./syntax.js";

const HEIGHT_KEY = "h3tela.promptH";

export function kindLabel(key) {
  const [kind, n] = key.split(":");
  return t(`prompt.kind.${kind}`, { n });
}

/** Cards in the order picture, video, audio, then number. */
export function sortKeys(keys) {
  return [...keys].sort((a, b) => {
    const [ka, na] = a.split(":"), [kb, nb] = b.split(":");
    return KINDS.indexOf(ka) - KINDS.indexOf(kb) || na - nb;
  });
}

/** Small picture of a card; sound gets an icon. */
export function cardThumb(key, card) {
  if (key.startsWith("audio") || !card.file) return h("span", { class: "pr-th pr-th-ic" }, icon("audio", 16));
  return h("img", { class: "pr-th", src: thumbUrl(card.file, 160), alt: "", loading: "lazy" });
}

/**
 * mountEditor(el, {value, onInput, cards, readonly, rows, placeholder, label, keepHeight, onFocus})
 * cards(): Map "image:1" -> Card (an extra text `unsent` = this card is not sent, with the reason),
 *          or null where tags mean nothing (首尾幀, 文生影片).
 */
export function mountEditor(el, opt) {
  const { onInput = () => {}, cards = () => new Map(), rows = 6, placeholder = "", label = "", keepHeight = false } = opt;
  let readonly = !!opt.readonly;
  const listId = `pr-list-${uid().slice(0, 8)}`;
  const paint = h("div", { class: "pr-paint", "aria-hidden": "true" });
  const layer = h("div", { class: "pr-layer", "aria-hidden": "true" }, paint);
  const ta = h("textarea", {
    class: "pr-ta", rows: String(rows), placeholder, "aria-label": label || t("prompt.title"),
    spellcheck: false, autocapitalize: "off", autocomplete: "off",
    "aria-autocomplete": "list", "aria-controls": listId, "aria-expanded": "false",
  });
  const list = h("div", { class: "pr-at", id: listId, role: "listbox", "aria-label": t("prompt.at.title") });
  list.hidden = true;
  const box = h("div", { class: "pr-ed" }, layer, ta, list);
  el.append(box);

  let composing = false, frame = 0, dead = false;
  let open = null;                       // {from, to, items, at}
  let dismissed = -1;                    // position of an "@" that was closed with Esc
  let fixed = 0, autoH = 0;              // height the user dragged; height we set

  if (keepHeight) {
    try { fixed = Number(localStorage.getItem(HEIGHT_KEY)) || 0; } catch { /* storage may be closed */ }
  }

  // ---- drawing ----
  function tagClass(tok, map) {
    if (tok.type !== "tag") return `pr-k-${tok.type}`;
    if (!map) return "pr-k-off";
    const card = map.get(tok.key);
    if (!card || card.unsent) return "pr-k-bad";
    return `pr-k-tag pr-k-${tok.key.split(":")[0]}`;
  }

  function draw() {
    frame = 0;
    if (dead) return;
    const text = ta.value, map = cards(), frag = document.createDocumentFragment();
    let at = 0;
    for (const tok of tokens(text)) {
      if (tok.s > at) frag.append(text.slice(at, tok.s));
      frag.append(h("span", { class: tagClass(tok, map) }, text.slice(tok.s, tok.e)));
      at = tok.e;
    }
    // The last character keeps an empty last line visible in the copy.
    frag.append(`${text.slice(at)}\u200b`);
    paint.replaceChildren(frag);
    size();
  }
  const redraw = () => { if (!frame) frame = requestAnimationFrame(draw); };

  function size() {
    if (!ta.offsetParent) return;
    if (fixed) {
      if (autoH !== fixed) { autoH = fixed; ta.style.height = `${fixed}px`; }
    } else {
      const max = Math.max(200, Math.round(window.innerHeight * 0.6));
      const y = ta.scrollTop;
      ta.style.height = "auto";
      autoH = Math.min(max, Math.max(ta.offsetHeight, ta.scrollHeight + 2));
      ta.style.height = `${autoH}px`;
      ta.scrollTop = y;
    }
    follow();
  }
  function follow() {
    paint.style.width = `${ta.clientWidth}px`;      // without the scroll bar
    paint.style.transform = `translateY(${-ta.scrollTop}px)`;
  }

  /** Place of a text position inside the box. */
  function caretAt(pos) {
    const walk = document.createTreeWalker(paint, NodeFilter.SHOW_TEXT);
    let left = pos, node = walk.nextNode();
    while (node && left > node.length) { left -= node.length; node = walk.nextNode(); }
    if (!node) return { x: 0, y: 0, line: 22 };
    const range = document.createRange();
    range.setStart(node, left);
    range.setEnd(node, Math.min(node.length, left + 1));
    const r = range.getClientRects()[0] || range.getBoundingClientRect(), b = box.getBoundingClientRect();
    return { x: r.left - b.left, y: r.top - b.top, line: r.height || 22 };
  }

  // ---- editing; execCommand keeps the browser's undo list ----
  function put(text, from = ta.selectionStart, to = ta.selectionEnd) {
    if (readonly) return;
    ta.focus({ preventScroll: true });
    ta.setSelectionRange(from, to);
    let ok = false;
    try { ok = text === "" ? document.execCommand("delete") : document.execCommand("insertText", false, text); } catch { ok = false; }
    if (!ok && (from !== to || text !== "")) {
      ta.setRangeText(text, from, to, "end");
      ta.dispatchEvent(new Event("input", { bubbles: true }));
    }
  }
  function insert(text) {
    const s = ta.selectionStart, before = ta.value[s - 1] || "";
    // A tag directly behind a Latin letter or digit reads as one word.
    put(/^</.test(text) && /[A-Za-z0-9]/.test(before) ? ` ${text}` : text);
  }
  function wrap(a, b) {
    const s = ta.selectionStart, e = ta.selectionEnd, inner = ta.value.slice(s, e);
    put(a + inner + b, s, e);
    ta.setSelectionRange(s + a.length, s + a.length + inner.length);
  }
  function replace(text) {
    if (text === ta.value) return;
    put(text, 0, ta.value.length);
  }
  function select(from, to) {
    ta.focus({ preventScroll: true });
    ta.setSelectionRange(from, to);
    const y = caretAt(from).y + ta.scrollTop;
    if (ta.scrollHeight > ta.clientHeight + 4) ta.scrollTop = Math.max(0, y - ta.clientHeight / 2);
    box.scrollIntoView({ block: "nearest" });
  }
  /** Select line n (from 1). */
  function line(n) {
    const lines = ta.value.split("\n");
    const i = Math.min(Math.max(1, n), lines.length) - 1;
    const from = lines.slice(0, i).reduce((a, x) => a + x.length + 1, 0);
    select(from, from + lines[i].length);
  }

  // ---- "@" list ----
  function close() {
    if (!open) return;
    open = null;
    list.hidden = true;
    clear(list);
    ta.setAttribute("aria-expanded", "false");
    ta.removeAttribute("aria-activedescendant");
  }
  function look() {
    if (composing || readonly) return;
    const map = cards(), pos = ta.selectionStart;
    if (!map || pos !== ta.selectionEnd) return close();
    const m = /(^|[^A-Za-z0-9.])[@＠]([^\s@＠<>|]{0,6})$/.exec(ta.value.slice(Math.max(0, pos - 9), pos));
    // "@圖1" searches by kind and number, any other word in the names and descriptions.
    const word = m ? m[2].toLowerCase() : "", query = m && (parseQuery(m[2]) || { word });
    if (!query) { dismissed = -1; return close(); }
    const from = pos - m[2].length - 1;
    if (from === dismissed) return close();
    const items = sortKeys(map.keys()).filter((k) => {
      const [kind, n] = k.split(":"), c = map.get(k);
      if (query.word) return `${c.name || ""} ${s2t(c.name || "")} ${c.desc || ""} ${s2t(c.desc || "")}`.toLowerCase().includes(query.word);
      return (!query.kind || kind === query.kind) && n.startsWith(query.n);
    });
    if (!items.length && (map.size || query.word)) return close();
    const first = items.findIndex((k) => !map.get(k).unsent);
    open = { from, to: pos, items, at: first };
    clear(list);
    if (!items.length) list.append(h("div", { class: "pr-at-empty" }, t("prompt.at.empty")));
    items.forEach((key, i) => {
      const card = map.get(key);
      const row = h("div", {
        class: "pr-at-row", role: "option", id: `${listId}-${i}`, "aria-disabled": card.unsent ? "true" : "false",
      }, cardThumb(key, card), h("span", { class: "pr-at-n" }, kindLabel(key)),
        h("span", { class: "pr-at-s" }, card.unsent ? t("prompt.tag.unsent", { why: card.unsent }) : card.desc || card.name || ""));
      row.addEventListener("pointerdown", (e) => e.preventDefault());      // the text keeps the focus
      row.addEventListener("click", () => { if (!card.unsent) { open.at = i; take(); } });
      list.append(row);
    });
    list.hidden = false;
    ta.setAttribute("aria-expanded", "true");
    if (frame) { cancelAnimationFrame(frame); draw(); }
    const c = caretAt(from), w = list.offsetWidth, room = box.clientWidth - w - 4;
    list.style.left = `${Math.max(0, Math.min(c.x, room))}px`;
    const below = c.y + c.line + 4, top = box.getBoundingClientRect().top;
    const over = top + below + list.offsetHeight > window.innerHeight && top + c.y - list.offsetHeight > 0;
    list.style.top = `${over ? c.y - list.offsetHeight - 4 : below}px`;
    mark();
  }
  function mark() {
    [...list.children].forEach((row, i) => {
      const on = i === open.at;
      row.classList.toggle("on", on);
      if (row.getAttribute("role")) row.setAttribute("aria-selected", String(on));
      if (!on) return;
      ta.setAttribute("aria-activedescendant", row.id);
      if (row.offsetTop < list.scrollTop) list.scrollTop = row.offsetTop;
      else if (row.offsetTop + row.offsetHeight > list.scrollTop + list.clientHeight) list.scrollTop = row.offsetTop + row.offsetHeight - list.clientHeight;
    });
  }
  function step(d) {
    const map = cards(), n = open.items.length;
    for (let k = 1, i = open.at; k <= n; k += 1) {
      i = (i + d + n) % n;
      if (!map.get(open.items[i])?.unsent) { open.at = i; break; }
    }
    mark();
  }
  function take() {
    const { from, to, items, at } = open;
    close();
    if (items[at]) put(tagOf(items[at]), from, to);
  }

  // ---- events ----
  ta.addEventListener("compositionstart", () => { composing = true; });
  ta.addEventListener("compositionend", () => { composing = false; look(); });
  ta.addEventListener("input", () => {
    redraw();
    onInput(ta.value);
    if (!composing) look();
  });
  ta.addEventListener("scroll", follow, { passive: true });
  ta.addEventListener("focus", () => opt.onFocus?.());
  ta.addEventListener("blur", close);
  ta.addEventListener("click", () => { if (open) look(); });
  ta.addEventListener("keydown", (e) => {
    if (!open || e.isComposing || e.keyCode === 229) return;
    if (e.key === "Escape") { dismissed = open.from; close(); }
    else if (!open.items.length) return;
    else if (e.key === "ArrowDown") step(1);
    else if (e.key === "ArrowUp") step(-1);
    else if ((e.key === "Enter" || e.key === "Tab") && !e.ctrlKey && !e.metaKey && !e.shiftKey && open.at >= 0) take();
    else return;
    e.preventDefault();
    e.stopPropagation();
  });
  ta.addEventListener("keyup", (e) => { if (/^(Arrow(Left|Right)|Home|End)$/.test(e.key) && open && !e.isComposing) look(); });
  // The browser's resize handle: a height that is not ours was dragged by the user.
  ta.addEventListener("pointerup", () => {
    if (!autoH || Math.abs(ta.offsetHeight - autoH) < 4) return;
    fixed = autoH = ta.offsetHeight;
    if (keepHeight) { try { localStorage.setItem(HEIGHT_KEY, String(fixed)); } catch { /* full or closed */ } }
    follow();
  });
  const watch = new ResizeObserver(() => follow());
  watch.observe(ta);
  let wide = 0;
  const seen = new ResizeObserver(() => { if (box.clientWidth !== wide) { wide = box.clientWidth; redraw(); } });
  seen.observe(box);

  function setReadonly(on) {
    readonly = !!on;
    ta.readOnly = readonly;
    box.classList.toggle("pr-ro", readonly);
    if (readonly) close();
  }
  ta.value = opt.value || "";
  setReadonly(readonly);
  draw();

  return {
    el: box, input: ta,
    get: () => ta.value,
    set(text) {
      if (text === ta.value) return;
      const s = ta.selectionStart, e = ta.selectionEnd, focused = document.activeElement === ta;
      ta.value = text;
      if (focused) ta.setSelectionRange(Math.min(s, text.length), Math.min(e, text.length));
      close();
      redraw();
    },
    insert, wrap, replace, select, line, setReadonly,
    composing: () => composing,
    refresh: redraw,
    focus: () => ta.focus(),
    unmount() {
      dead = true;
      if (frame) cancelAnimationFrame(frame);
      watch.disconnect();
      seen.disconnect();
      box.remove();
    },
  };
}
