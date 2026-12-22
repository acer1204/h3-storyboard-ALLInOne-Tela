// Picture of the running job: the newest preview is loaded as a whole and then swapped in,
// so no connection stays open and nothing flashes.
import { h } from "../core/dom.js";
import { t } from "../core/i18n.js";

export function mountLive(host) {
  const vids = [0, 1].map(() => {
    const v = h("video", { class: "g-livevid", playsinline: true, loop: true, hidden: true, "aria-label": t("gen.live.title") });
    v.muted = true;
    return v;
  });
  host.append(...vids);
  let front = 0;
  let want = null;
  let shown = "";
  let ctl = null;
  let dead = false;
  const urls = ["", ""];
  const name = (x) => (x ? `${x.id}/${x.tick}` : "");

  async function load() {
    if (ctl || dead || !want || name(want) === shown || document.hidden) return;
    const job = want;
    ctl = new AbortController();
    const timer = setTimeout(() => ctl?.abort(), 20000);
    let blob = null;
    try {
      const r = await fetch(`/api/jobs/${job.id}/preview?v=${job.tick}`, { signal: ctl.signal, cache: "no-store" });
      if (r.ok) blob = await r.blob();
    } catch { /* the next tick tries again */ }
    clearTimeout(timer);
    ctl = null;
    if (dead) return;
    shown = name(job);
    if (blob && want?.id === job.id) put(blob);
    if (want && name(want) !== shown) load();
  }

  function put(blob) {
    const back = 1 - front;
    const v = vids[back];
    if (urls[back]) URL.revokeObjectURL(urls[back]);
    urls[back] = URL.createObjectURL(blob);
    v.src = urls[back];
    v.addEventListener("loadeddata", () => {
      if (dead) return;
      front = back;
      vids[back].hidden = false;
      vids[1 - back].hidden = true;
      vids[1 - back].pause();
      v.play().catch(() => {});
      host.classList.add("has");
    }, { once: true });
  }
  function clear() {
    want = null;
    shown = "";
    ctl?.abort();
    host.classList.remove("has");
    vids.forEach((v, i) => {
      v.hidden = true;
      if (v.getAttribute("src")) { v.pause(); v.removeAttribute("src"); v.load(); }
      if (urls[i]) { URL.revokeObjectURL(urls[i]); urls[i] = ""; }
    });
  }
  document.addEventListener("visibilitychange", load);
  return {
    set(id, tick) { if (want && want.id !== id) clear(); want = { id, tick }; load(); },
    clear,
    unmount() { clear(); dead = true; document.removeEventListener("visibilitychange", load); vids.forEach((v) => v.remove()); },
  };
}
