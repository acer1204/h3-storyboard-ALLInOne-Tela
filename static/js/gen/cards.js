// Media cards: nine pictures, three videos, three sounds. Numbers are fixed, gaps are allowed.
import { h } from "../core/dom.js";
import { t } from "../core/i18n.js";
import { post } from "../core/api.js";
import { toast, ask, sheet, menu, longPress, busy } from "../core/ui.js";
import * as draft from "../core/draft.js";
import { icon as ico } from "../core/icons.js";
import { Binder, number, select } from "./bind.js";
import { frames } from "./controls.js";
import { fill, uploadOf, onUpload, dismiss, ACCEPT } from "./uploads.js";
import {
  LIMIT, cardKind, cardNo, cardLabel, cardTag, clock, clone, ensureCss, errText, filled, fileUrl, freeVideo,
  infoLine, insertTag, isRef, num, same, setVideo, span, thumbUrl,
} from "./util.js";

const DND = "application/x-h3tela-card";
const ROLES = {
  image: ["", "person", "face", "sheet", "scene", "object", "style", "storyboard", "other"],
  video: ["", "source", "motion", "other"],
  audio: ["", "song", "speech", "timbre", "other"],
};
const PERSONS = ["", ..."ABCDEFGHI"];
const SIZES = ["原始", "匹配参考图", "360P", "480P", "540P", "640P", "720P"];

const setText = (el, x) => { if (el.textContent !== x) el.textContent = x; };
const setSrc = (img, src) => { if (img.getAttribute("src") !== src) { if (src) img.src = src; else img.removeAttribute("src"); } };

export function mountCards(el, { ws, kinds = ["image", "video", "audio"], roles = true, max = {} }) {
  ensureCss();
  const b = new Binder(ws);
  const most = (kind) => Math.min(LIMIT[kind], max[kind] || LIMIT[kind]);   // cells shown; a filled one past it stays visible
  const root = h("div", { class: "g-cards" });
  const cells = new Map();
  let picked = "";
  let focused = "";
  const offs = [];

  const input = h("input", { type: "file", multiple: true, hidden: true });
  input.addEventListener("change", () => {
    if (input.files.length) fill(ws, picked, input.files, live(), max);
    input.value = "";
  });
  const choose = (key) => {
    picked = key;
    input.accept = ACCEPT[cardKind(key)];
    input.click();
  };

  // Kinds the present mode can use at all.
  const live = () => kinds.filter((k) => shown(k));
  function shown(kind) {
    const f = b.form;
    if (ws === "story" || isRef(f.mode)) return kind !== "audio" || !b.eff?.remake || filled(b.d, ["audio"]).length > 0;
    if (f.mode === "fl") return kind === "image" || (kind === "video" && f.cn?.on);
    return f.cn?.on && kind !== "audio";
  }

  const drop = h("div", { class: "g-drop" }, ico("plus", 15), h("span", null, t("gen.cards.drop")));
  const none = h("p", { class: "g-note", hidden: true }, t("gen.cards.none"));
  root.append(input, drop, none);

  // 人物替換 needs exactly one clip and one person; everything else stands folded below them
  const two = ws === "replace";
  const extra = h("div", { class: "g-cards" });
  const extraName = h("summary");
  const fold = h("details", { class: "g-roles" }, extraName, extra);
  for (const kind of two ? ["video", "image", "audio"].filter((k) => kinds.includes(k)) : kinds) {
    const must = two && kind !== "audio";
    const list = h("div", { class: `g-kind g-${kind}s${must ? " g-must" : ""}` });
    const more = must ? h("div", { class: `g-kind g-${kind}s` }) : list;
    const count = h("span", { class: "g-count" });
    const note = h("p", { class: "g-note", hidden: true });
    const sec = h("section", { class: "g-sec" }, h("div", { class: "g-sechead" }, h("b", null, t(must ? `gen.cards.must.${kind}` : `gen.cards.${kind}`)), must ? h("span", { class: "badge b-mut" }, t("gen.cards.needed")) : count), list, note);
    for (let n = 1; n <= LIMIT[kind]; n++) {
      const key = `${kind}:${n}`;
      const cell = kind === "image" ? pictureCell(key) : kind === "video" ? videoCell(key) : audioCell(key);
      cells.set(key, cell);
      (n === 1 ? list : more).append(cell.el);
      // sounds and videos: only the next free place, so the empty ones do not look like something to fill in
      const used = (k) => !!b.d.cards[k] || !!uploadOf(ws, k);
      b.add(() => {
        let last = most(kind);
        if (kind !== "image") { last = 0; for (let i = 1; i <= most(kind); i++) if (used(`${kind}:${i}`)) last = i; last++; }
        else if (ws === "fl") {              // one or two pictures are the rule: whole rows, one free place at least
          last = 0;
          for (let i = 1; i <= 9; i++) if (used(`image:${i}`)) last = i;
          last = Math.max(3, Math.ceil((last + 1) / 3) * 3);
        }
        cell.el.hidden = n > Math.min(last, most(kind)) && !used(key);
      });
    }
    (two && !must ? extra : root).append(sec);
    if (must) extra.prepend(h("section", { class: "g-sec" }, h("div", { class: "g-sechead" }, h("b", null, t(`gen.cards.more.${kind}`))), more));
    if (kind === "image" && ws === "fl") root.append(frames(b));
    b.add(() => {
      sec.hidden = !shown(kind);
      sec.classList.toggle("half", must || (!two && kind !== "image" && ["video", "audio"].every((k) => kinds.includes(k) && shown(k))));   // side by side
      setText(count, `${filled(b.d, [kind]).length}/${most(kind)}`);
      count.hidden = most(kind) === 1;
      const x = kind === "audio" && b.eff?.remake ? t("gen.cards.remakeAudio") : hintOf(kind);
      setText(note, x);
      note.hidden = !x;
    });
  }
  if (two) {
    root.append(fold);
    const others = () => filled(b.d, kinds).filter((k) => !["image:1", "video:1"].includes(k)).length;
    let had = 0;
    b.add(() => {
      const n = others();
      setText(extraName, n ? t("gen.cards.extraN", { n }) : t("gen.cards.extra"));
      if (n > had) fold.open = true;        // a new card must not vanish in a closed box
      had = n;
    });
    const reveal = (e) => {
      const hit = e.detail?.ws === ws && [...extra.querySelectorAll("[data-field]")].some((x) => String(e.detail.field || "").startsWith(x.dataset.field));
      if (hit) fold.open = true;
    };
    window.addEventListener("h3:focus", reveal);
    offs.push(() => window.removeEventListener("h3:focus", reveal));
  }
  function hintOf(kind) {
    if (["story", "rfilm"].includes(ws)) return "";   // those pages explain their cards themselves
    if (kind === "image" && b.mode === "fl") return t("gen.cards.hintFrames");
    if (kind === "image" && b.ref) return t(b.mode === "replace" ? "gen.cards.hintReplace" : "gen.cards.hintImage");
    if (kind === "audio" && b.ref) return t("gen.cards.hintAudio");
    if (kind === "video" && b.mode === "multi") return t("gen.cards.hintMotion");
    if (kind === "video" && b.mode === "replace") return t("gen.cards.hintSource");
    return "";
  }
  b.add(() => {
    const any = kinds.some(shown);
    none.hidden = any;
    drop.hidden = !any;
    if (ws === "t2v") el.hidden = !any && !filled(b.d, kinds).length;   // an empty panel would look like a missing step
  });
  if (roles) root.append(roleList(b, kinds, shown));
  for (const c of cells.values()) b.add(c.sync);
  offs.push(onUpload((w) => { if (w === ws) b.later(); }));

  // ---- shared parts of a cell ----
  const reasonOf = (key) => (b.pf?.cards?.unsent || []).find((x) => x.card === key)?.reason || "";

  function shell(key, cls = "") {
    const kind = cardKind(key);
    const hit = h("button", { type: "button", class: "g-hit" });
    const x = h("button", { type: "button", class: "sx" }, ico("close", 12));
    x.setAttribute("aria-label", t("gen.menu.remove") + " " + cardLabel(key));
    const plus = h("span", { class: "plus" }, "+");
    const lab = h("span", { class: "slab" });
    const flag = h("span", { class: "g-flag", hidden: true });
    const why = h("span", { class: "g-unsent", hidden: true });
    const up = h("div", { class: "g-up", hidden: true }, h("span"), h("div", { class: "bar" }, h("i")));
    const slot = h("div", { class: `slot g-slot ${cls}` }, h("span", { class: "sno" }, String(cardNo(key))), hit, plus, lab, flag, why, up, x);
    slot.dataset.card = key;

    hit.addEventListener("click", () => {
      if (uploadOf(ws, key)) return;
      if (draft.get(ws).cards[key]) openMenu(hit, key);
      else choose(key);
    });
    hit.addEventListener("focus", () => { focused = key; });
    x.addEventListener("click", () => {
      if (uploadOf(ws, key)) dismiss(ws, key);
      else draft.setCard(ws, key, null);
      b.later();
    });
    slot.addEventListener("contextmenu", (e) => {
      if (!draft.get(ws).cards[key]) return;
      e.preventDefault();
      openMenu({ x: e.clientX, y: e.clientY }, key);
    });
    longPress(slot, () => { if (draft.get(ws).cards[key]) openMenu(hit, key); });

    slot.addEventListener("dragstart", (e) => {
      if (!draft.get(ws).cards[key]) { e.preventDefault(); return; }
      e.dataTransfer.setData(DND, `${ws}|${key}`);
      e.dataTransfer.setData(`${DND}-${kind}`, "1");
      e.dataTransfer.effectAllowed = "move";
      slot.classList.add("dragging");
    });
    slot.addEventListener("dragend", () => slot.classList.remove("dragging"));
    const accepts = (e) => e.dataTransfer.types.includes("Files") || e.dataTransfer.types.includes(`${DND}-${kind}`);
    slot.addEventListener("dragover", (e) => {
      if (!accepts(e)) return;
      e.preventDefault();
      e.stopPropagation();
      slot.classList.add("dragover");
    });
    slot.addEventListener("dragleave", () => slot.classList.remove("dragover"));
    slot.addEventListener("drop", (e) => {
      slot.classList.remove("dragover");
      root.classList.remove("over");
      if (!accepts(e)) return;
      e.preventDefault();
      e.stopPropagation();
      if (e.dataTransfer.files.length) { fill(ws, key, e.dataTransfer.files, live(), max); return; }
      const [w, from] = e.dataTransfer.getData(DND).split("|");
      if (w === ws && from && from !== key) draft.swapCards(ws, from, key);
    });

    function sync() {
      const card = b.d.cards[key];
      const u = uploadOf(ws, key);
      slot.classList.toggle("has", !!card);
      slot.classList.toggle("gone", !!card?.gone);
      slot.draggable = !!card && !u;
      plus.hidden = !!card || !!u;
      x.hidden = !card && !u;
      hit.setAttribute("aria-label", card ? `${cardLabel(key)}: ${card.name}` : t("gen.cards.add", { card: cardLabel(key) }));
      hit.title = card ? card.name : "";
      const r = card ? reasonOf(key) : "";
      setText(why, r);
      why.hidden = !r;
      slot.classList.toggle("unsent", !!r);
      up.hidden = !u;
      if (u) {
        up.classList.toggle("bad", !!u.error);
        setText(up.firstChild, u.error || (u.p >= 1 ? t("gen.up.checking") : `${Math.round(u.p * 100)}%`));
        up.title = u.error || u.name;
        up.querySelector("i").style.width = `${Math.round(u.p * 100)}%`;
      }
      let f = "";
      if (card?.gone) f = t("gen.gone");
      else if (card && b.mode === "fl" && kind === "image") {
        const n = cardNo(key);
        f = [b.form.first === n && t("gen.first"), b.form.last === n && t("gen.last")].filter(Boolean).join(" · ");
      } else if (card && kind === "image" && isRef(b.mode) && Object.keys(b.form.looks?.[cardNo(key)] || {}).length) f = t("gen.cards.looks");
      setText(flag, f);
      flag.hidden = !f;
      return card;
    }
    return { slot, lab, sync };
  }

  function pictureCell(key) {
    const s = shell(key);
    s.slot.dataset.field = `cards.${key}`;
    const img = h("img", { alt: "", loading: "lazy", draggable: false });
    s.slot.prepend(img);
    return {
      el: s.slot,
      sync() {
        const c = s.sync();
        setSrc(img, c ? thumbUrl(c.file, 320) : "");
        img.hidden = !c;
        setText(s.lab, c ? (c.role ? t(`gen.role.${c.role}`) + (c.person || "") : cardLabel(key)) : cardLabel(key));
      },
    };
  }

  function videoCell(key) {
    const s = shell(key, "wide");
    const vid = h("video", { playsinline: true, loop: true, preload: "metadata" });
    vid.muted = true;
    s.slot.prepend(vid);
    const name = h("b", { class: "g-name" });
    const info = h("p", { class: "g-meta" });
    const playBtn = h("button", { type: "button", class: "btn ghost mini" }, ico("play", 13), h("span", null, t("gen.playRange")));
    const setBtn = h("button", { type: "button", class: "btn ghost mini" }, ico("sliders", 13), h("span", null, t("gen.opts.title")));
    const trim = trimFields(b, key);
    // these two views show the same range in the timeline, once is enough
    trim.hidden = playBtn.hidden = key === "video:1" && ["multi", "replace"].includes(ws);
    const box = h("div", { class: "g-side" }, name, info, trim.hidden ? null : trim, h("div", { class: "g-btns" }, playBtn, setBtn));
    const row = h("div", { class: "g-vrow" }, s.slot, box);
    row.dataset.field = `cards.${key}`;
    let once = false;
    const range = () => span(draft.get(ws).cards[key]);
    vid.addEventListener("timeupdate", () => {
      const [a, z] = range();
      if (z && vid.currentTime >= z - 0.02) {
        if (once) { vid.pause(); once = false; vid.muted = true; } else vid.currentTime = a;
      } else if (vid.currentTime < a - 0.3) vid.currentTime = a;
    });
    s.slot.addEventListener("pointerenter", (e) => { if (e.pointerType === "mouse") vid.muted = false; });
    s.slot.addEventListener("pointerleave", (e) => { if (e.pointerType === "mouse" && !once) vid.muted = true; });
    playBtn.addEventListener("click", () => {
      once = true;
      vid.loop = false;
      vid.muted = false;
      vid.currentTime = range()[0];
      vid.play().catch(() => { vid.muted = true; vid.play().catch(() => {}); });
    });
    setBtn.addEventListener("click", () => openOpts(ws, key));
    let src = "";
    return {
      el: row,
      stop: () => freeVideo(vid),
      sync() {
        const c = s.sync();
        row.classList.toggle("has", !!c);
        box.hidden = !c;
        vid.hidden = !c || c.gone;
        setText(s.lab, c ? "" : cardLabel(key));
        const next = c && !c.gone ? fileUrl(c.file) : "";
        if (next !== src) {
          src = next;
          if (next) {
            vid.poster = thumbUrl(c.file, 320);
            setVideo(vid, next, { prio: 1, onattach: (v) => { if (!matchMedia("(prefers-reduced-motion:reduce)").matches) v.play().catch(() => {}); } });
          } else freeVideo(vid);
        }
        if (!c) return;
        setText(name, `${cardLabel(key)}  ${c.name}`);
        setText(info, infoLine(c) + (c.opts ? ` · ${optText(c.opts)}` : ""));
      },
    };
  }

  function audioCell(key) {
    const add = h("button", { type: "button", class: "g-addrow" }, ico("plus", 14), h("span", null, cardLabel(key)));
    add.addEventListener("click", () => choose(key));
    add.addEventListener("focus", () => { focused = key; });
    const tag = h("span", { class: "g-tag" }, cardLabel(key));
    const name = h("b", { class: "g-name" });
    const info = h("span", { class: "g-meta" });
    const player = h("audio", { controls: true, preload: "none" });
    const more = h("button", { type: "button", class: "btn ghost mini g-sq" }, ico("dots", 15));
    more.setAttribute("aria-label", t("gen.menu.open", { card: cardLabel(key) }));
    more.addEventListener("click", () => openMenu(more, key));
    const del = h("button", { type: "button", class: "btn ghost mini g-sq" }, ico("close", 13));
    del.setAttribute("aria-label", t("gen.menu.remove") + " " + cardLabel(key));
    del.addEventListener("click", () => { draft.setCard(ws, key, null); b.later(); });
    const why = h("p", { class: "g-note why", hidden: true });
    const desc = descField(b, key, t("gen.cards.audioDesc"));
    const body = h("div", { class: "g-arow" },
      h("div", { class: "g-ahead" }, tag, name, more, del), info, player, trimFields(b, key), why, desc);
    const up = h("div", { class: "g-upline", hidden: true }, h("span"), h("div", { class: "bar" }, h("i")));
    const stop = h("button", { type: "button", class: "btn ghost mini g-sq" }, ico("close", 13));
    stop.setAttribute("aria-label", t("gen.cancel"));
    stop.addEventListener("click", () => dismiss(ws, key));
    up.append(stop);
    const el2 = h("div", { class: "g-awrap" }, add, up, body);
    el2.dataset.field = `cards.${key}`;
    el2.addEventListener("dragover", (e) => { if (e.dataTransfer.types.includes("Files")) { e.preventDefault(); e.stopPropagation(); el2.classList.add("dragover"); } });
    el2.addEventListener("dragleave", () => el2.classList.remove("dragover"));
    el2.addEventListener("drop", (e) => {
      if (!e.dataTransfer.files.length) return;
      e.preventDefault();
      e.stopPropagation();
      el2.classList.remove("dragover");
      root.classList.remove("over");
      fill(ws, key, e.dataTransfer.files, live(), max);
    });
    return {
      el: el2,
      sync() {
        const c = b.d.cards[key];
        const u = uploadOf(ws, key);
        add.hidden = !!c || !!u;
        body.hidden = !c || !!u;
        up.hidden = !u;
        if (u) {
          setText(up.firstChild, u.error || `${u.name} ${Math.round(u.p * 100)}%`);
          up.classList.toggle("bad", !!u.error);
          up.querySelector("i").style.width = `${Math.round(u.p * 100)}%`;
        }
        setSrc(player, c && !c.gone ? fileUrl(c.file) : "");
        if (!c) return;
        setText(name, c.name);
        name.title = c.name;
        setText(info, c.gone ? t("gen.gone") : infoLine(c));
        const r = reasonOf(key);
        setText(why, r);
        why.hidden = !r;
      },
    };
  }

  // ---- menu of a filled card ----
  function openMenu(anchor, key) {
    const c = draft.get(ws).cards[key];
    if (!c) return;
    const kind = cardKind(key);
    const n = cardNo(key);
    const mode = b.mode;
    const items = [];
    const add = (id, label, icon, run, why = "") => items.push({ id, label, icon, disabled: !!why, why, run });
    if (kind === "image" && mode === "fl") {
      add("first", t("gen.menu.first"), "image", () => draft.patch(ws, "form.first", n, "gen"));
      add("last", t("gen.menu.last"), "image", () => draft.patch(ws, "form.last", n, "gen"));
    }
    if (kind !== "audio") add("view", t("gen.menu.view"), "eye", () => openView(c, cardLabel(key)));
    if (isRef(mode) && ws !== "story") add("tag", t("gen.menu.tag", { tag: cardTag(key) }), "plus", () => insertTag(ws, key));
    if (kind === "image" && isRef(mode) && ws !== "story") {
      add("looks", t("gen.menu.looks"), "person", async () => {
        try { (await import("../prompt/looks.js")).openLooks(ws, n); } catch (e) { toast(errText(e), { kind: "error" }); }
      });
    }
    if (kind === "video") {
      add("frame", t("gen.menu.frame"), "image", () => openFrame(ws, key));
      add("opts", t("gen.opts.title"), "sliders", () => openOpts(ws, key));
    }
    add("replace", t("gen.menu.replace"), "swap", () => choose(key));
    add("library", t("gen.menu.library"), "film", () => fromLibrary(ws, key));
    if (most(kind) > 1) add("move", t("gen.menu.move"), "next", () => moveTo(anchor, key));
    add("remove", t("gen.menu.remove"), "close", () => { draft.setCard(ws, key, null); b.later(); });
    menu(anchor, items);
  }

  function moveTo(anchor, key) {
    const kind = cardKind(key);
    const d = draft.get(ws);
    const items = [];
    for (let n = 1; n <= most(kind); n++) {
      const to = `${kind}:${n}`;
      if (to === key) continue;
      items.push({
        id: to,
        label: d.cards[to] ? t("gen.menu.swapWith", { card: cardLabel(to), name: d.cards[to].name }) : t("gen.menu.moveTo", { card: cardLabel(to) }),
        icon: d.cards[to] ? "swap" : "next",
        run: () => draft.swapCards(ws, key, to),
      });
    }
    // The first menu closes with the same click; open the second one after that.
    setTimeout(() => menu(anchor, items), 0);
  }

  // ---- whole area: drop, paste, library ----
  const lib = h("button", { type: "button", class: "btn ghost mini" }, ico("film", 13), h("span", null, t("gen.menu.library")));
  lib.addEventListener("click", () => fromLibrary(ws, "", live(), max));
  const clearAll = h("button", { type: "button", class: "btn ghost mini" }, h("span", null, t("gen.cards.clear")));
  clearAll.addEventListener("click", async () => {
    const list = filled(draft.get(ws), kinds);
    if (!list.length) return;
    const a = await ask({
      title: t("gen.cards.clear"), body: t("gen.cards.clearAsk", { n: list.length }),
      buttons: [{ id: "no", label: t("gen.cancel"), kind: "ghost" }, { id: "yes", label: t("gen.cards.clear"), kind: "danger" }],
    });
    if (a?.id === "yes") { list.forEach((k) => draft.setCard(ws, k, null)); b.later(); }
  });
  const tools = h("div", { class: "g-btns" }, lib, clearAll);
  root.append(tools);
  b.add(() => {
    const any = kinds.some(shown);
    tools.hidden = !any && !filled(b.d, kinds).length;
    clearAll.disabled = !filled(b.d, kinds).length;
  });

  drop.addEventListener("click", () => {
    input.accept = live().map((k) => ACCEPT[k]).join(",");
    picked = "";
    input.click();
  });
  const over = (e) => {
    if (!e.dataTransfer.types.includes("Files")) return;
    e.preventDefault();
    root.classList.add("over");
  };
  root.addEventListener("dragover", over);
  root.addEventListener("dragleave", (e) => { if (!root.contains(e.relatedTarget)) root.classList.remove("over"); });
  root.addEventListener("drop", (e) => {
    root.classList.remove("over");
    if (!e.dataTransfer.files.length) return;
    e.preventDefault();
    fill(ws, "", e.dataTransfer.files, live(), max);
  });
  const paste = (e) => {
    const files = [...(e.clipboardData?.files || [])];
    if (!files.length || !root.isConnected || root.closest("[hidden]") || document.querySelector(".modal.on")) return;
    e.preventDefault();
    const at = focused && !draft.get(ws).cards[focused] && root.contains(document.activeElement) ? focused : "";
    fill(ws, at, files, live(), max);
  };
  document.addEventListener("paste", paste);

  el.append(root);
  b.sync();
  return {
    unmount() {
      document.removeEventListener("paste", paste);
      offs.forEach((off) => off());
      for (const c of cells.values()) c.stop?.();
      b.destroy();
      root.remove();
    },
  };
}

// ---- fields of a card -----------------------------------------------------------------------------------

function trimFields(b, key) {
  const path = `cards.${key}.trim`;
  const get = (i) => {
    const v = b.d.cards[key]?.trim?.[i] || 0;
    return i === 1 && !v ? "" : v;
  };
  const set = (i, v) => {
    const c = b.d.cards[key];
    if (!c) return;
    const dur = c.info?.duration || 0;
    const next = [...(c.trim || [0, 0])];
    next[i] = Math.round((Number(v) || 0) * 10) / 10;
    if (i === 1 && dur && next[1] >= dur - 0.05) next[1] = 0;
    if (!same(next, c.trim)) b.set(path, next);
  };
  const max = () => b.d.cards[key]?.info?.duration || 86400;
  const mk = (i, label) => {
    const o = {
      path: `${path}.${i}`, label, min: 0, step: 0.1, free: true, blank: i === 1, lazy: true, max: 86400,
      get: () => get(i), set: (v) => set(i, v),
      snap: (v) => Math.min(max(), Math.round(v * 10) / 10),
      placeholder: () => (i === 1 ? num(max(), 1) : "0"),
    };
    return number(b, o);
  };
  const bad = h("p", { class: "g-note why", hidden: true });
  const box = h("div", { class: "g-trim" }, mk(0, t("gen.trim.start")), mk(1, t("gen.trim.end")), bad);
  box.dataset.field = path;
  b.add(() => {
    const c = b.d.cards[key];
    box.hidden = !c;
    if (!c) return;
    const [a, z] = span(c);
    const x = z && z - a < 0.5 ? t("gen.trim.short") : "";
    setText(bad, x);
    bad.hidden = !x;
  });
  return box;
}

function descField(b, key, label) {
  const area = h("textarea", { class: "area g-desc", rows: 2, maxlength: 600, placeholder: label });
  area.setAttribute("aria-label", label);
  area.addEventListener("input", (e) => { if (!e.isComposing) b.set(`cards.${key}.desc`, area.value); });
  area.addEventListener("compositionend", () => b.set(`cards.${key}.desc`, area.value));
  const box = h("div", { class: "g-fld" }, area);
  box.dataset.field = `cards.${key}.desc`;
  b.add(() => {
    const v = b.d.cards[key]?.desc || "";
    if (document.activeElement !== area && area.value !== v) area.value = v;
  });
  return box;
}

/** What each card is: facts for the AI writer. */
function roleList(b, kinds, shown) {
  const list = h("div", { class: "g-rolelist" });
  const box = h("details", { class: "g-roles" }, h("summary", null, t("gen.roles.title")), h("p", { class: "g-note" }, t("gen.roles.note")), list);
  for (const kind of kinds) {
    for (let n = 1; n <= LIMIT[kind]; n++) {
      const key = `${kind}:${n}`;
      const has = () => !!b.d.cards[key];
      const img = kind === "audio" ? ico("audio", 20) : h("img", { alt: "", loading: "lazy" });
      const role = select(b, {
        path: `cards.${key}.role`, label: `${cardLabel(key)} ${t("gen.roles.role")}`, show: has,
        options: () => ROLES[kind].map((r) => [r, r ? t(`gen.role.${r}`) : t("gen.role.auto")]),
      });
      const parts = [role];
      if (kind === "image") {
        parts.push(select(b, {
          path: `cards.${key}.person`, label: `${cardLabel(key)} ${t("gen.roles.person")}`,
          show: () => has() && ["person", "face", "sheet"].includes(b.d.cards[key].role),
          options: () => PERSONS.map((p) => [p, p ? t("gen.roles.personN", { p }) : t("gen.roles.personNone")]),
        }));
        const ck = h("input", { type: "checkbox" });
        ck.addEventListener("change", () => b.set(`cards.${key}.no_bg`, ck.checked));
        parts.push(h("label", { class: "g-check" }, ck, h("span", null, t("gen.roles.noBg"))));
        b.add(() => { ck.checked = !!b.d.cards[key]?.no_bg; });
      }
      if (kind !== "audio") parts.push(descField(b, key, t("gen.roles.desc")));
      const row = h("div", { class: "g-role" }, h("div", { class: "g-rolepic" }, img, h("span", null, cardLabel(key))), h("div", { class: "g-roleform" }, ...parts));
      list.append(row);
      b.add(() => {
        row.hidden = !has();
        if (has() && kind !== "audio") setSrc(img, thumbUrl(b.d.cards[key].file, 160));
      });
    }
  }
  b.add(() => { box.hidden = !kinds.some((k) => shown(k) && filled(b.d, [k]).length); });
  return box;
}

const optText = (o) => t("gen.opts.text", { fps: o.fps || t("gen.opts.source"), size: sizeName(o.size) });
const sizeName = (s) => (s === "原始" ? t("gen.opts.orig") : s === "匹配参考图" ? t("gen.opts.match") : s);

/** 影片媒體設定: decode rate and size. The cut itself stays in seconds; the server counts the frames. */
export function openOpts(ws, key) {
  const card = draft.get(ws).cards[key];
  if (!card) return;
  const cur = clone(card.opts || { fps: 24, size: "720P" });
  const on = h("input", { type: "checkbox" });
  on.checked = !!card.opts;
  const fps = h("input", { class: "inp", type: "number", min: 0, max: 120, step: 1, inputmode: "numeric" });
  fps.value = cur.fps;
  const size = h("select", { class: "inp" }, ...SIZES.map((s) => { const o = h("option", null, sizeName(s)); o.value = s; return o; }));
  size.value = cur.size;
  const form = h("div", { class: "g-two" },
    h("div", { class: "fld" }, h("span", { class: "flabel" }, t("gen.opts.fps")), fps, h("p", { class: "g-note" }, t("gen.opts.fpsNote"))),
    h("div", { class: "fld" }, h("span", { class: "flabel" }, t("gen.opts.size")), size, h("p", { class: "g-note" }, t("gen.opts.sizeNote"))));
  fps.setAttribute("aria-label", t("gen.opts.fps"));
  size.setAttribute("aria-label", t("gen.opts.size"));
  const lock = () => { fps.disabled = size.disabled = !on.checked; };
  on.addEventListener("change", lock);
  lock();
  const s = sheet({
    title: `${t("gen.opts.title")} · ${cardLabel(key)}`,
    body: h("div", { class: "g-sheet" }, h("p", { class: "g-note" }, t("gen.opts.note")),
      h("label", { class: "g-check" }, on, h("span", null, t("gen.opts.on"))), form),
    buttons: [
      { id: "no", label: t("gen.cancel"), kind: "ghost", run: () => s.close() },
      { id: "ok", label: t("gen.apply"), kind: "primary", run: () => {
        const f = Math.min(120, Math.max(0, Math.round(Number(fps.value) || 0)));
        draft.patch(ws, `cards.${key}.opts`, on.checked ? { fps: f, size: size.value } : null, "gen");
        s.close();
      } },
    ],
  });
}

function openView(card, title) {
  const src = fileUrl(card.file);
  const video = card.info?.kind === "video";
  const m = video
    ? h("video", { src, controls: true, playsinline: true, autoplay: true, class: "g-big" })
    : h("img", { src, alt: card.name, class: "g-big" });
  m.addEventListener("error", () => m.replaceWith(h("p", { class: "empty" }, t("gen.goneLong"))));
  sheet({
    title: `${title} · ${card.name}`, wide: true, body: h("div", { class: "g-sheet" }, m, h("p", { class: "g-meta" }, infoLine(card))),
    onClose: () => { if (video) { m.pause(); m.removeAttribute("src"); m.load(); } },
  });
}

/** Take one frame of a video card and put it into a picture card. */
export function openFrame(ws, key) {
  const card = draft.get(ws).cards[key];
  if (!card) return;
  const vid = h("video", { src: fileUrl(card.file), controls: true, playsinline: true, class: "g-big" });
  vid.muted = true;
  const at = h("span", { class: "g-meta" });
  const show = () => setText(at, clock(vid.currentTime, 2));
  vid.addEventListener("timeupdate", show);
  vid.addEventListener("loadedmetadata", () => { vid.currentTime = span(card)[0]; show(); }, { once: true });
  const to = h("select", { class: "inp" });
  to.setAttribute("aria-label", t("gen.frame.to"));
  const d = draft.get(ws);
  for (let n = 1; n <= LIMIT.image; n++) {
    const used = d.cards[`image:${n}`];
    const o = h("option", null, used ? t("gen.frame.over", { card: cardLabel(`image:${n}`), name: used.name }) : cardLabel(`image:${n}`));
    o.value = n;
    to.append(o);
  }
  to.value = [1, 2, 3, 4, 5, 6, 7, 8, 9].find((n) => !d.cards[`image:${n}`]) || 9;
  const take = async (t0, button) => {
    try {
      const asset = await busy(button, post("/api/assets/frame", { file: card.file, t: t0 }, { timeout: 180000 }));
      await draft.setCard(ws, `image:${to.value}`, asset, `${card.name.replace(/\.[^.]+$/, "")}_${t0 === "last" ? "last" : num2(t0)}.png`);
      toast(t("gen.frame.done", { card: cardLabel(`image:${to.value}`) }), { kind: "ok" });
      s.close();
    } catch (e) { toast(errText(e), { kind: "error" }); }
  };
  const now = h("button", { type: "button", class: "btn" }, t("gen.frame.now"));
  const last = h("button", { type: "button", class: "btn ghost" }, t("gen.frame.last"));
  now.addEventListener("click", () => take(Math.round(vid.currentTime * 1000) / 1000, now));
  last.addEventListener("click", () => take("last", last));
  const s = sheet({
    title: t("gen.menu.frame"), wide: true,
    body: h("div", { class: "g-sheet" }, vid, at, h("div", { class: "fld" }, h("span", { class: "flabel" }, t("gen.frame.to")), to), h("div", { class: "g-btns" }, now, last)),
    onClose: () => { vid.pause(); vid.removeAttribute("src"); vid.load(); },
  });
}
const num2 = (x) => Number(x).toFixed(2).replace(".", "-");

/** Choose files that are already here: library, uploads, results. */
export async function fromLibrary(ws, key, kinds = null, max = {}) {
  let pick;
  try { ({ pick } = await import("../records/picker.js")); } catch (e) { toast(errText(e), { kind: "error" }); return; }
  try {
    const want = key ? [cardKind(key)] : kinds;
    const got = await pick({ kinds: want, multi: !key, from: ["assets", "output", "history"] });
    if (!got?.length) return;
    let left = 0;
    for (const x of got) {
      if (key) { await draft.setCard(ws, key, x, x.name); break; }
      const kind = x.info?.kind || want[0];
      const d = draft.get(ws);
      const most = max[kind] || LIMIT[kind];
      let n = 1;
      while (n <= most && d.cards[`${kind}:${n}`]) n++;
      if (n > most) left++;
      else await draft.setCard(ws, `${kind}:${n}`, x, x.name);
    }
    if (left) toast(t("gen.up.left", { n: left }), { kind: "warn" });
  } catch (e) { toast(errText(e), { kind: "error" }); }
}

