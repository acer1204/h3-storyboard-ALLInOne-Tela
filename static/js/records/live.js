// Live preview of a running job: loads the newest clip as a whole, then swaps it in without a flash.
import { h } from '../core/dom.js';
import { t } from '../core/i18n.js';

export function livePreview(box) {
  let video = null;
  let url = '';
  let shown = -1;
  let want = null;
  let busy = false;
  let dead = false;
  let abort = null;

  async function next() {
    if (busy || dead || !want || want.tick === shown || document.hidden) return;
    busy = true;
    const { id, tick } = want;
    abort = new AbortController();
    const timer = setTimeout(() => abort.abort(), 20000);
    try {
      const res = await fetch(`/api/jobs/${id}/preview?v=${tick}`, { signal: abort.signal, cache: 'no-store' });
      if (res.ok) {
        const blob = await res.blob();
        if (!dead) put(blob);
      }
      shown = tick;
    } catch { /* the next tick tries again */ } finally {
      clearTimeout(timer);
      busy = false;
      if (!dead && want && want.tick !== shown && want.tick !== tick) next();
    }
  }
  function put(blob) {
    const old = url;
    url = URL.createObjectURL(blob);
    if (!video) {
      video = h('video', { class: 'rc-live', playsinline: true, muted: true, loop: true, autoplay: true, 'aria-label': t('records.preview.live') });
      video.addEventListener('dblclick', async () => {
        try { await (document.fullscreenElement ? document.exitFullscreen() : box.requestFullscreen()); } catch { /* not allowed here */ }
      });
      box.append(video);
    }
    video.src = url;
    video.play().catch(() => {});
    if (old) URL.revokeObjectURL(old);
  }
  document.addEventListener('visibilitychange', next);
  return {
    on: () => !!video,
    set(id, tick) { want = { id, tick }; next(); },
    stop() {
      dead = true;
      document.removeEventListener('visibilitychange', next);
      if (abort) abort.abort();
      if (video) { video.pause(); video.removeAttribute('src'); video.load(); video.remove(); video = null; }
      if (url) URL.revokeObjectURL(url);
    },
  };
}
