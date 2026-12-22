// One to three pictures or clips with one transport: side by side, wipe line, or only the result.
import { h } from "../core/dom.js";
import { t } from "../core/i18n.js";
import { icon } from "../core/icons.js";
import { clock, ensureCss, fileUrl, freeVideo, refKey, setVideo, thumbUrl } from "./util.js";

const DRIFT = 0.15;
const FRAME = 1 / 24;
let muted = false; // choice of this page visit, shared by all players
let looped = true;

/**
 * items: [{file, kind: "video"|"image", caption, offset}]; time of an item = main.currentTime + offset.
 * jump() adds choices of the caller to the row of views: {list: [[id, label]], on, go(id)}; with `on` they are the only ones.
 * play({from, to}) plays only that part of the main item.
 */
export function mountPlayer(el, { items = [], main = 0, view = "side", onView, jump = null } = {}) {
  ensureCss();
  const panes = h("div", { class: "g-panes", tabindex: 0, role: "group", "aria-label": t("gen.pl.area") });
  const knob = h("button", { type: "button", class: "g-wipe", role: "slider", "aria-label": t("gen.pl.wipe"), "aria-valuemin": 0, "aria-valuemax": 100 }, h("i"));
  const stageBox = h("div", { class: "g-plbox" }, panes, knob);
  const ib = (name, label, run) => h("button", { type: "button", class: "g-ib", title: label, "aria-label": label, onclick: run }, icon(name, 17));
  const bPlay = ib("play", t("gen.pl.play"), () => (playing() ? pause() : play()));
  const bMute = ib("volume", t("gen.pl.mute"), () => { muted = !muted; sound(); });
  const bLoop = ib("refresh", t("gen.pl.loop"), () => { looped = !looped; bLoop.classList.toggle("on", looped); bLoop.setAttribute("aria-pressed", looped); });
  const bFull = ib("fullscreen", t("gen.pl.full"), () => full());
  const bar = h("input", { type: "range", class: "g-seek", min: 0, max: 1, step: 0.01, value: 0, "aria-label": t("gen.pl.seek") });
  const time = h("span", { class: "g-pltime" });
  const views = h("div", { class: "seg g-seg g-views", role: "radiogroup", "aria-label": t("gen.pl.view") });
  const transport = h("div", { class: "g-transport" }, bPlay, bar, time, bMute, bLoop, bFull, views);
  const root = h("div", { class: "g-player" }, stageBox, transport);
  el.append(root);

  let list = [];
  let head = 0;
  let want = view;
  let wipe = 50;
  let raf = 0;
  let stopAt = null;
  let scrubbing = false;

  const lead = () => list[head]?.vid || null;
  const others = () => list.filter((p, i) => i !== head && p.vid);
  const playing = () => { const v = lead(); return !!v && !v.paused && !v.ended; };
  const len = () => lead()?.duration || 0;
  const inView = (p) => now() !== "single" || p === list[head];

  function options() {
    const o = [];
    if (list.length > 1) o.push(["side", t("gen.pl.side")]);
    if (list.length === 2) o.push(["slider", t("gen.pl.slider")]);
    o.push(["single", t("gen.pl.single")]);
    return o;
  }
  const now = () => (options().some((x) => x[0] === want) ? want : options()[0][0]);

  function makePane(item) {
    const cap = h("figcaption");
    const gone = h("span", { class: "g-gone", hidden: true }, icon("warn", 20), h("span", null, t("gen.goneLong")));
    const p = { item, key: `${item.kind}|${refKey(item.file)}`, vid: null, cap };
    let media;
    if (item.kind === "image") {
      media = h("img", { alt: item.caption || "", src: fileUrl(item.file) });
      media.addEventListener("load", () => ratio(p, media.naturalWidth, media.naturalHeight));
      media.addEventListener("error", () => { gone.hidden = false; });
    } else {
      media = h("video", { playsinline: true, preload: "auto", poster: thumbUrl(item.file, 640) });
      p.vid = media;
      media.addEventListener("loadedmetadata", () => { gone.hidden = true; ratio(p, media.videoWidth, media.videoHeight); if (p !== list[head]) follow(p, true); tick(); });
      media.addEventListener("error", () => { if (media.getAttribute("src")) { gone.hidden = false; tick(); } });
      for (const ev of ["play", "pause", "timeupdate", "seeked", "durationchange"]) media.addEventListener(ev, () => { if (p === list[head]) tick(); });
      media.addEventListener("ended", () => { if (p === list[head]) ended(); });
    }
    p.el = h("figure", { class: "g-pane" }, media, gone, cap);
    return p;
  }

  function ratio(p, w, hgt) {
    if (!w || !hgt) return;
    p.el.style.setProperty("--ar", String(w / hgt));
    if (p === list[head]) panes.style.setProperty("--ar", String(w / hgt));
  }

  function setItems(next, mainIndex = head) {
    const old = [...list];
    const at = lead()?.currentTime || 0;
    const was = list[head]?.key;
    list = next.slice(0, 3).map((item) => {
      const key = `${item.kind}|${refKey(item.file)}`;
      const i = old.findIndex((p) => p.key === key);
      const p = i >= 0 ? old.splice(i, 1)[0] : makePane(item);
      p.item = item;
      if (p.cap.textContent !== (item.caption || "")) p.cap.textContent = item.caption || "";
      p.cap.hidden = !item.caption;
      return p;
    });
    for (const p of old) { if (p.vid) freeVideo(p.vid); p.el.remove(); }
    head = Math.min(mainIndex, Math.max(0, list.length - 1));
    if (list[head] && !list[head].vid) head = Math.max(0, list.findIndex((p) => p.vid));
    list.forEach((p, i) => { if (panes.children[i] !== p.el) panes.insertBefore(p.el, panes.children[i] || null); });
    if (list[head]?.key !== was) { stopAt = null; bar.value = 0; }
    const v = list[head]?.vid;
    if (v?.videoWidth) ratio(list[head], v.videoWidth, v.videoHeight);
    arrange();
    sound();
    others().forEach((p) => follow(p, true));
    if (list[head]?.key === was && v && Math.abs(v.currentTime - at) > 0.3 && v.readyState) v.currentTime = at;
    tick();
  }

  function arrange() {
    const cur = now();
    root.dataset.view = cur;
    root.dataset.count = list.length;
    knob.hidden = cur !== "slider";
    list.forEach((p, i) => {
      p.el.hidden = !inView(p);
      p.el.classList.toggle("top", cur === "slider" && i === 1);
      if (!p.vid) return;
      if (inView(p)) setVideo(p.vid, fileUrl(p.item.file), { prio: p === list[head] ? 9 : 8, onattach: () => { if (p !== list[head]) follow(p, true); } });
      else freeVideo(p.vid);
    });
    setWipe(wipe);
    const j = jump?.() || null;
    const o = j?.on ? j.list : [...options(), ...(j?.list || [])];
    const on = j?.on || cur;
    views.hidden = o.length < 2;
    views.replaceChildren(...o.map(([id, label]) => h("button", {
      type: "button", role: "radio", "aria-checked": id === on, class: id === on ? "on" : "", onclick: () => {
        if (j?.list.some((x) => x[0] === id)) { j.go(id); return; }
        want = id;
        arrange();
        if (playing()) others().forEach((p) => follow(p, true));
        onView?.(id);
      },
    }, label)));
    transport.hidden = !lead();
  }

  function setWipe(x) {
    wipe = Math.min(100, Math.max(0, x));
    panes.style.setProperty("--wipe", `${wipe}%`);
    knob.style.left = `${wipe}%`;
    knob.setAttribute("aria-valuenow", Math.round(wipe));
  }

  /** Bring a second clip to the time of the main one; start or stop it with it. */
  function follow(p, hard = false) {
    const v = p.vid;
    const m = lead();
    if (!v || !m || !v.getAttribute("src") || !v.readyState) return;
    const to = m.currentTime + (p.item.offset || 0);
    const out = to < 0 || (v.duration && to > v.duration);
    if (out) { if (!v.paused) v.pause(); v.currentTime = to < 0 ? 0 : v.duration; return; }
    if (hard ? Math.abs(v.currentTime - to) > 0.02 : Math.abs(v.currentTime - to) > DRIFT) v.currentTime = to;
    v.playbackRate = m.playbackRate;
    if (playing() && v.paused) v.play().catch(() => {});
    if (!playing() && !v.paused) v.pause();
  }

  function tick() {
    const v = lead();
    const d = len();
    const at = v?.currentTime || 0;
    if (d) bar.max = d;
    if (!scrubbing) bar.value = at;
    bar.style.setProperty("--done", `${d ? (at / d) * 100 : 0}%`);
    time.textContent = `${clock(at)} / ${clock(d)}`;
    bar.setAttribute("aria-valuetext", clock(at));
    const p = playing();
    if (bPlay.dataset.on !== String(p)) {
      bPlay.dataset.on = p;
      bPlay.replaceChildren(icon(p ? "pause" : "play", 17));
      bPlay.setAttribute("aria-label", t(p ? "gen.pl.pause" : "gen.pl.play"));
      bPlay.title = t(p ? "gen.pl.pause" : "gen.pl.play");
    }
    if (stopAt !== null && at >= stopAt - 0.02) { const to = stopAt; stopAt = null; pause(); seek(to); return; }
    if (!p) others().forEach((x) => follow(x, true));
    if (p && !raf) raf = requestAnimationFrame(loop);
  }
  function loop() {
    raf = 0;
    if (!playing()) return;
    others().forEach((p) => follow(p));
    tick();
  }
  function ended() {
    if (looped && stopAt === null) { seek(0); play(); } else tick();
  }

  function play({ from, to } = {}) {
    const v = lead();
    if (!v) return;
    stopAt = to ?? null;
    if (from !== undefined) seek(from);
    else if (v.ended) seek(0);
    const run = () => v.play().catch((e) => {
      if (e.name !== "NotAllowedError") return;
      muted = true; // the browser only lets silent clips start
      sound();
      v.play().catch(() => {});
    });
    if (v.getAttribute("src")) run();
    others().forEach((p) => { if (inView(p)) p.vid.play().then(() => { if (!playing()) p.vid.pause(); }).catch(() => {}); });
  }
  function pause() { lead()?.pause(); others().forEach((p) => p.vid.pause()); }
  function seek(x) {
    const v = lead();
    if (!v) return;
    const go = () => { v.currentTime = Math.min(v.duration || x, Math.max(0, x)); others().forEach((p) => follow(p, true)); tick(); };
    if (v.readyState) go();
    else v.addEventListener("loadedmetadata", go, { once: true });
  }
  function sound() {
    list.forEach((p, i) => { if (p.vid) p.vid.muted = i === head ? muted : true; });
    bMute.replaceChildren(icon(muted ? "mute" : "volume", 17));
    bMute.setAttribute("aria-pressed", muted);
    bMute.title = t(muted ? "gen.pl.unmute" : "gen.pl.mute");
    bMute.setAttribute("aria-label", bMute.title);
  }
  function full() {
    if (document.fullscreenElement) { document.exitFullscreen(); return; }
    if (root.requestFullscreen) root.requestFullscreen().catch(() => {});
    else lead()?.webkitEnterFullscreen?.(); // iPhone knows only the single video
  }

  bLoop.classList.toggle("on", looped);
  bLoop.setAttribute("aria-pressed", looped);
  bar.addEventListener("input", () => { scrubbing = true; stopAt = null; seek(Number(bar.value)); });
  bar.addEventListener("change", () => { scrubbing = false; });
  panes.addEventListener("click", () => { if (now() !== "slider") (playing() ? pause() : play()); });
  panes.addEventListener("keydown", (e) => {
    if (e.target !== panes || e.ctrlKey || e.altKey || e.metaKey) return;
    const v = lead();
    if (!v) return;
    if (e.key === " ") { e.preventDefault(); if (playing()) pause(); else play(); }
    else if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
      e.preventDefault();
      pause();
      seek(v.currentTime + (e.key === "ArrowLeft" ? -1 : 1) * (e.shiftKey ? 1 : FRAME));
    }
  });
  const slide = (e) => { const r = panes.getBoundingClientRect(); setWipe(((e.clientX - r.left) / r.width) * 100); };
  stageBox.addEventListener("pointerdown", (e) => {
    if (now() !== "slider" || e.button) return;
    stageBox.setPointerCapture(e.pointerId);
    slide(e);
    const move = (x) => slide(x);
    const up = () => { stageBox.removeEventListener("pointermove", move); stageBox.removeEventListener("pointerup", up); stageBox.removeEventListener("pointercancel", up); };
    stageBox.addEventListener("pointermove", move);
    stageBox.addEventListener("pointerup", up);
    stageBox.addEventListener("pointercancel", up);
  });
  knob.addEventListener("keydown", (e) => {
    const s = { ArrowLeft: -2, ArrowRight: 2, Home: -100, End: 100 }[e.key];
    if (!s) return;
    e.preventDefault();
    setWipe(wipe + s);
  });

  setItems(items, main);
  return {
    play, pause, seek, setItems,
    get time() { return lead()?.currentTime || 0; },
    unmount() {
      cancelAnimationFrame(raf);
      list.forEach((p) => { if (p.vid) freeVideo(p.vid); });
      list = [];
      root.remove();
    },
  };
}
