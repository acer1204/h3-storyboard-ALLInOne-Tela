// 比較兩個結果: both films in one player, with the settings that differ.
import { h, clear } from '../core/dom.js';
import { t } from '../core/i18n.js';
import { sheet } from '../core/ui.js';
import { fileUrl } from '../core/api.js';
import { btn, loadingBox, errorBox, jobTitle, jobWsName, when, num, kindOf, show } from './common.js';
import { getJob } from './actions.js';
import { presetName } from '../gen/util.js';

/** Player of the generate view; null when its module cannot be loaded. */
export async function loadPlayer() {
  try {
    const m = await import('../gen/player.js');
    return m.mountPlayer || null;
  } catch {
    return null;
  }
}

/** Plain synchronised players, used only when the shared player is missing. */
export function plainPlayer(el, { items }) {
  const wrap = h('div', { class: 'rc-plain' });
  const vids = [];
  for (const it of items) {
    const kind = it.kind || kindOf(it.file.path);
    const m = h(kind === 'image' ? 'img' : 'video', kind === 'image' ? { alt: it.caption || '' } : { controls: true, playsinline: true, preload: 'metadata' });
    m.src = fileUrl(it.file);
    if (kind !== 'image') { m.muted = vids.length > 0; vids.push(m); }
    wrap.append(h('figure', null, m, h('figcaption', null, it.caption || '')));
  }
  if (vids.length > 1) {
    const main = vids[0];
    main.addEventListener('play', () => vids.slice(1).forEach((v) => v.play().catch(() => {})));
    main.addEventListener('pause', () => vids.slice(1).forEach((v) => v.pause()));
    main.addEventListener('timeupdate', () => vids.slice(1).forEach((v) => { if (Math.abs(v.currentTime - main.currentTime) > 0.12) v.currentTime = main.currentTime; }));
    main.addEventListener('seeked', () => vids.slice(1).forEach((v) => { v.currentTime = main.currentTime; }));
  }
  el.append(wrap);
  return {
    play: () => vids[0] && vids[0].play().catch(() => {}),
    pause: () => vids.forEach((v) => v.pause()),
    unmount() { vids.forEach((v) => { v.pause(); v.removeAttribute('src'); v.load(); }); wrap.remove(); },
  };
}

function facts(job) {
  const d = job.draft || {};
  const f = d.form || {};
  const e = (job.check && job.check.effective) || {};
  const last = (job.results || [])[job.results.length - 1] || {};
  return [
    ['mode', jobWsName(job)],
    ['time', when(job.created)],
    ['seed', job.seed],
    ['size', last.size || (job.check && job.check.numbers && job.check.numbers.size) || ''],
    ['seconds', last.seconds ? num(last.seconds, 2) : ''],
    ['preset', presetName(f.preset, e.preset_name)],
    ['sampler', f.sampler || t('records.by_preset')],
    ['steps', f.steps || (job.check && job.check.numbers && job.check.numbers.steps) || t('records.by_preset')],
    ['cfg', f.cfg || (e.cfg != null ? e.cfg : '')],
    ['checkpoint', d.models && d.models.checkpoint],
    ['loras', ((job.sent && job.sent.loras) || []).map((l) => `${l.lora} × ${l.strength}`).join('\n')],
    ['window', f.window && f.window.on ? `${f.window.frames} / ${f.window.overlap}` : t('records.off')],
    ['elapsed', last.elapsed ? t('records.sec', { n: last.elapsed }) : ''],
    ['prompt', f.prompt],
  ].map(([k, v]) => [k, v == null ? '' : String(v)]);
}

export function openCompare(idA, idB) {
  const body = h('div', { class: 'rc rc-cmp' }, loadingBox());
  let player = null;
  let closed = false;
  const box = sheet({
    title: t('records.compare'), body, wide: true,
    onClose: () => { closed = true; if (player) player.unmount(); player = null; },
  });

  async function load() {
    clear(body);
    body.append(loadingBox());
    try {
      const [a, b, mount] = await Promise.all([getJob(idA), getJob(idB), loadPlayer()]);
      if (closed) return;
      draw(a, b, mount);
    } catch (e) {
      if (closed) return;
      clear(body);
      body.append(errorBox(e, load));
    }
  }
  function draw(a, b, mount) {
    clear(body);
    const stage = h('div', { class: 'rc-cmp-p' });
    body.append(stage);
    if (a.final && b.final) {
      const cap = (j, l) => `${l} · ${jobTitle(j)} · ${t('records.seed_n', { n: j.seed })}`;
      player = (mount || plainPlayer)(stage, {
        items: [{ file: a.final, kind: 'video', caption: cap(a, 'A'), offset: 0 }, { file: b.final, kind: 'video', caption: cap(b, 'B'), offset: 0 }],
        main: 0, view: 'side', onView: () => {},
      });
    } else stage.append(h('p', { class: 'hint' }, t('records.compare_missing')));
    const fa = facts(a);
    const fb = facts(b);
    const table = h('table', { class: 'rc-table' }, h('thead', null, h('tr', null, h('th', null, ''), h('th', null, 'A'), h('th', null, 'B'))));
    const tb = h('tbody', null);
    let same = 0;
    fa.forEach(([key, va], i) => {
      const vb = fb[i][1];
      if (!va && !vb) return;
      const tr = h('tr', { class: va === vb ? 'rc-same' : 'rc-diff' }, h('th', { scope: 'row' }, t(`records.fact.${key}`)), h('td', null, va || '-'), h('td', null, vb || '-'));
      if (va === vb) { same += 1; tr.hidden = true; }
      tb.append(tr);
    });
    table.append(tb);
    const toggle = btn(t('records.show_same', { n: same }), {
      onclick: () => { const open = toggle.getAttribute('aria-pressed') !== 'true'; toggle.setAttribute('aria-pressed', String(open)); tb.querySelectorAll('.rc-same').forEach((r) => show(r, open)); },
    });
    toggle.setAttribute('aria-pressed', 'false');
    body.append(h('div', { class: 'row rc-head2' }, h('b', null, t('records.differences')), h('span', { class: 'rc-gap' }), same ? toggle : ''), h('div', { class: 'rc-scroll' }, table));
    if (same === tb.children.length) body.append(h('p', { class: 'hint' }, t('records.no_difference')));
  }
  load();
  return box;
}
