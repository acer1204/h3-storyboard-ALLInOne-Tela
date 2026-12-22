// Film strip of a video card: choose the range, look at single frames, find the cuts.
import { h } from "../core/dom.js";
import { t } from "../core/i18n.js";
import { post } from "../core/api.js";
import { busy } from "../core/ui.js";
import { icon } from "../core/icons.js";
import { Binder } from "./bind.js";
import { cardLabel, cardNo, channel, clock, ensureCss, errText, fileUrl, isRef, num, refKey, same, sec, setVideo, freeVideo, span } from "./util.js";
import { byCuts, findCuts, knownCuts, shotsOf, toFilm } from "./cuts.js";

const MIN = 0.5; // shortest range in seconds
const r1 = (x) => Math.round(x * 10) / 10;

export function mountTimeline(el, { ws, card = "video:1" }) {
  ensureCss();
  const b = new Binder(ws);
  const bus = channel(ws);
  const field = `cards.${card}.trim`;

  const head = h("p", { class: "g-meta g-tlname" });
  const pic = h("div", { class: "g-tlpic" });
  const vid = h("video", { playsinline: true, class: "g-tlvid", hidden: true });
  const view = h("div", { class: "g-tlview" }, pic, vid, h("span", { class: "g-tltime" }));
  const strip = h("img", { alt: "", draggable: false });
  const marks = h("div", { class: "g-marks" });
  const dimA = h("i", { class: "g-dim" });
  const dimB = h("i", { class: "g-dim" });
  const mk = (cls, label) => {
    const x = h("button", { type: "button", class: `g-handle ${cls}`, role: "slider" });
    x.setAttribute("aria-label", label);
    return x;
  };
  const ha = mk("a", t("gen.trim.start"));
  const hb = mk("b", t("gen.trim.end"));
  const body = h("div", { class: "g-sel" });
  const needle = h("i", { class: "g-needle" });
  const track = h("div", { class: "g-track" }, strip, marks, dimA, dimB, body, needle, ha, hb);
  const msg = h("p", { class: "g-note", hidden: true });
  const chips = h("div", { class: "g-shots", hidden: true });

  const mkNum = (label) => {
    const i = h("input", { class: "inp", type: "number", step: 0.1, min: 0, inputmode: "decimal" });
    i.setAttribute("aria-label", label);
    return i;
  };
  const inA = mkNum(t("gen.trim.start"));
  const inB = mkNum(t("gen.trim.end"));
  const sel = h("span", { class: "g-meta" });
  const btn = (name, label, run, note = "") => {
    const x = h("button", { type: "button", class: "btn ghost mini", title: note }, icon(name, 14), h("span", null, label));
    x.addEventListener("click", () => run(x));
    return x;
  };
  const bPlay = btn("play", t("gen.tl.play"), () => playSel());
  const bAll = btn("restore", t("gen.tl.all"), () => commit(0, dur));
  const bCuts = btn("cut", t("gen.tl.cuts"), (x) => cuts(x), t("gen.tl.cutsNote"));
  const bShots = btn("film", t("gen.tl.byShot"), (x) => busy(x, byCuts(ws)), t("gen.tl.byShotNote"));
  const longText = h("p", { class: "g-note" });
  const long = h("div", { class: "g-long", hidden: true }, longText, btn("person", t("gen.film.go"), () => toFilm(ws)));
  const tools = h("div", { class: "g-tltools" },
    h("label", { class: "g-tlnum", "data-field": `${field}.0` }, h("span", null, t("gen.trim.start")), inA),
    h("label", { class: "g-tlnum", "data-field": `${field}.1` }, h("span", null, t("gen.trim.end")), inB),
    sel, h("div", { class: "g-btns" }, bPlay, bAll, bCuts, bShots));
  const root = h("section", { class: "panel g-tl" }, h("div", { class: "g-tlhead" }, h("b", null, t("gen.tl.title", { card: cardLabel(card) })), head),
    h("div", { class: "g-tlrow" }, view, h("div", { class: "g-tlmain" }, track, chips)), msg, tools, long);
  root.dataset.field = field;
  el.append(root);

  let key = "";
  let file = null;
  let dur = 0;
  let a = 0;
  let z = 0;
  let at = 0;
  let sprite = null;
  let drag = null;
  let once = null;
  let dead = false;

  const say = (text, bad = false) => { msg.textContent = text; msg.hidden = !text; msg.classList.toggle("why", bad); };

  function load(c) {
    key = refKey(c.file);
    file = c.file;
    dur = c.info?.duration || 0;
    sprite = null;
    at = span(c)[0];
    strip.removeAttribute("src");
    pic.style.backgroundImage = "none";
    freeVideo(vid);
    vid.hidden = true;
    say(t("gen.tl.loading"));
    const mine = key;
    const width = [480, 800, 1200, 1600].find((w) => w >= track.clientWidth * Math.min(2, devicePixelRatio || 1)) || 1600;
    const fail = (e) => { if (!dead && mine === key) say(t("gen.tl.failed", { text: errText(e) }), true); };
    post("/api/video/strip", { file, width }).then((s) => {
      if (dead || mine !== key) return;
      strip.src = fileUrl(s.file);
      dur = s.duration || dur;
      say("");
      paint();
    }).catch(fail);
    post("/api/video/scrub", { file }).then((s) => {
      if (dead || mine !== key) return;
      sprite = { ...s, url: fileUrl(s.file) };
      picture();
    }).catch(fail);
    drawCuts();
  }

  function paint() {
    if (!dur) return;
    const pa = (a / dur) * 100;
    const pz = (z / dur) * 100;
    ha.style.left = `${pa}%`;
    hb.style.left = `${pz}%`;
    body.style.left = `${pa}%`;
    body.style.width = `${pz - pa}%`;
    dimA.style.width = `${pa}%`;
    dimB.style.left = `${pz}%`;
    dimB.style.width = `${100 - pz}%`;
    needle.style.left = `${(at / dur) * 100}%`;
    for (const [x, v] of [[ha, a], [hb, z]]) {
      x.setAttribute("aria-valuemin", 0);
      x.setAttribute("aria-valuemax", num(dur));
      x.setAttribute("aria-valuenow", num(v, 1));
      x.setAttribute("aria-valuetext", sec(v, 1));
    }
    if (document.activeElement !== inA) inA.value = num(a, 1);
    if (document.activeElement !== inB) inB.value = num(z, 1);
    inA.max = inB.max = num(dur);
    const follow = b.form.follow && isRef(b.mode) && cardNo(card) === 1 && b.pf?.numbers?.frames && !drag;
    sel.textContent = t("gen.tl.sel", { n: num(z - a, 1) }) + (follow ? ` · ${t("gen.frames", { n: b.pf.numbers.frames })}` : "");
    for (const c of chips.children) c.classList.toggle("on", Math.abs(c.a - a) < 0.06 && Math.abs(c.z - z) < 0.06);
  }

  function picture() {
    view.lastChild.textContent = clock(at);
    if (!sprite || !sprite.count) return;
    const i = Math.min(sprite.count - 1, Math.max(0, Math.round(at / sprite.step)));
    const cols = sprite.cols;
    const rows = Math.ceil(sprite.count / cols);
    const x = i % cols;
    const y = Math.floor(i / cols);
    pic.style.aspectRatio = `${sprite.cell_w} / ${sprite.cell_h}`;
    pic.style.backgroundImage = `url("${sprite.url}")`;
    pic.style.backgroundSize = `${cols * 100}% ${rows * 100}%`;
    pic.style.backgroundPosition = `${cols > 1 ? (x / (cols - 1)) * 100 : 0}% ${rows > 1 ? (y / (rows - 1)) * 100 : 0}%`;
  }

  /** Move the needle. The stage shows the frame too when it is there; nothing starts to play. */
  function seek(to, tell = true) {
    at = Math.min(dur, Math.max(0, to));
    if (!vid.hidden) { vid.pause(); vid.hidden = true; once = null; }
    picture();
    paint();
    if (tell && cardNo(card) === 1) bus.emit("seek", { t: at, a, b: z });
  }

  function commit(na, nz) {
    let x = Math.max(0, Math.min(r1(na), dur - MIN));
    let y = Math.min(dur, Math.max(nz >= dur - 0.05 ? dur : r1(nz), x + MIN));
    if (dur < MIN) { x = 0; y = dur; }
    a = x;
    z = y;
    const trim = [x, y >= dur - 0.05 ? 0 : y];
    if (!same(trim, b.d.cards[card]?.trim)) {
      b.set(field, trim);
      if (isRef(b.mode) && cardNo(card) === 1 && !b.form.follow) b.set("form.follow", true);
      bus.emit("range", { a, b: z });
    }
    paint();
  }

  const timeOf = (e) => {
    const r = track.getBoundingClientRect();
    return Math.min(dur, Math.max(0, ((e.clientX - r.left) / r.width) * dur));
  };
  track.addEventListener("pointerdown", (e) => {
    if (e.button || !dur) return;
    const hit = e.target.closest(".g-handle");
    const kind = hit === ha ? "a" : hit === hb ? "b" : e.target === body && z - a < dur - 0.05 ? "move" : "seek";
    drag = { kind, x: e.clientX, from: timeOf(e), a, z, moved: false };
    track.setPointerCapture(e.pointerId);
    if (hit) hit.focus();
    if (kind === "seek") seek(drag.from);
    e.preventDefault();
  });
  track.addEventListener("pointermove", (e) => {
    if (!drag) return;
    if (!drag.moved && Math.abs(e.clientX - drag.x) < 4) return;
    drag.moved = true;
    const now = timeOf(e);
    if (drag.kind === "a") { a = Math.min(r1(now), z - MIN); seek(Math.max(0, a)); a = Math.max(0, a); }
    else if (drag.kind === "b") { z = Math.max(now >= dur - 0.05 ? dur : r1(now), a + MIN); z = Math.min(dur, z); seek(z); }
    else if (drag.kind === "move") {
      const len = drag.z - drag.a;
      a = Math.min(dur - len, Math.max(0, r1(drag.a + now - drag.from)));
      z = a + len;
      seek(a);
    } else seek(now);
    paint();
  });
  const end = (e) => {
    if (!drag) return;
    const g = drag;
    drag = null;
    if (g.kind !== "seek" && g.moved) commit(a, z);
    else if (g.kind === "move") seek(timeOf(e));
    paint();
  };
  track.addEventListener("pointerup", end);
  track.addEventListener("pointercancel", () => { if (drag) { a = drag.a; z = drag.z; drag = null; paint(); } });
  for (const [x, which] of [[ha, "a"], [hb, "b"]]) {
    x.addEventListener("keydown", (e) => {
      const step = { ArrowLeft: -0.1, ArrowRight: 0.1, ArrowDown: -0.1, ArrowUp: 0.1, PageDown: -1, PageUp: 1 }[e.key];
      const to = e.key === "Home" ? 0 : e.key === "End" ? dur : step ? (which === "a" ? a : z) + step * (e.shiftKey ? 10 : 1) : null;
      if (to === null) return;
      e.preventDefault();
      if (which === "a") commit(Math.min(to, z - MIN), z);
      else commit(a, Math.max(to, a + MIN));
      seek(which === "a" ? a : z);
    });
  }
  inA.addEventListener("change", () => { commit(Math.min(Number(inA.value) || 0, z - MIN), z); inA.value = num(a, 1); seek(a); });
  inB.addEventListener("change", () => { commit(a, Number(inB.value) || dur); inB.value = num(z, 1); seek(z); });

  function playSel() {
    if (cardNo(card) === 1 && bus.emit("play", { a, b: z })) return;
    vid.hidden = false;
    once = z;
    const go = () => { vid.currentTime = a; vid.play().catch(() => { vid.muted = true; vid.play().catch(() => {}); }); };
    vid.muted = false;
    if (vid.getAttribute("src")) go();
    else setVideo(vid, fileUrl(file), { prio: 3, onattach: go });
  }
  vid.addEventListener("timeupdate", () => {
    at = vid.currentTime;
    if (once !== null && at >= once - 0.02) { vid.pause(); vid.hidden = true; once = null; at = z; }
    picture();
    paint();
  });

  async function cuts(button) {
    const mine = key;
    say(t("gen.tl.finding"));
    try {
      const r = await busy(button, findCuts(file, { onProgress: (x) => { if (mine === key) say(t("gen.tl.findingP", { n: Math.round((x.done || 0) * 100) })); } }));
      if (dead || mine !== key) return;
      say(r.cuts.length ? t("gen.tl.found", { n: r.cuts.length }) : t("gen.tl.noCuts"));
      drawCuts();
    } catch (e) { if (!dead && mine === key) say(t("gen.tl.cutsFailed", { text: errText(e) }), true); }
  }

  function drawCuts() {
    const r = file ? knownCuts(file) : null;
    marks.replaceChildren(...(r && dur ? r.cuts.map((c) => {
      const m = h("i", { class: c.kind === "suspect" ? "maybe" : "" });
      m.style.left = `${(c.t / dur) * 100}%`;
      m.title = `${clock(c.t, 2)}${c.kind === "suspect" ? ` ${t("gen.tl.suspect")}` : ""}`;
      return m;
    }) : []));
    const shots = r && dur && r.cuts.length ? shotsOf(r, dur) : [];
    chips.hidden = !shots.length;
    chips.replaceChildren(...shots.map(([x, y], i) => {
      const c = h("button", { type: "button", class: "fchip" }, t("gen.tl.shot", { n: i + 1, len: num(y - x, 1) }));
      c.a = r1(x);
      c.z = y >= dur - 0.05 ? dur : r1(y);
      c.addEventListener("click", () => { commit(c.a, c.z); seek(a); });
      return c;
    }));
    paint();
  }

  b.add(() => {
    const c = b.d.cards[card];
    const show = !!c && !c.gone;
    root.hidden = !show;
    if (!show) { key = ""; return; }
    if (refKey(c.file) !== key) load(c);
    head.textContent = [c.name, sec(c.info?.duration || 0), c.info?.w ? `${c.info.w}×${c.info.h}` : "", c.info?.fps ? `${num(c.info.fps)} fps` : ""].filter(Boolean).join(" · ");
    bShots.hidden = !(isRef(b.mode) && ["multi", "replace"].includes(ws) && cardNo(card) === 1);
    const tooLong = ws === "replace" && (b.pf?.issues || []).some((i) => i.code === "long_pass");
    long.hidden = !tooLong;
    if (tooLong) longText.textContent = t("gen.film.why", { n: num(span(c)[1] - span(c)[0], 1) });
    if (!drag) {
      const [x, y] = span(c);
      a = x;
      z = Math.min(y || dur, dur || y);
      paint();
    }
  });
  b.sync();
  return {
    unmount() { dead = true; freeVideo(vid); b.destroy(); root.remove(); },
  };
}
