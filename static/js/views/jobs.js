// 任務: the running job with live preview, waiting jobs in order, finished jobs as cards.
import { get as sget, set as sset, on as son } from '../core/store.js';
import { post, del } from '../core/api.js';
import { h, clear, keyed, fmtDur } from '../core/dom.js';
import { t } from '../core/i18n.js';
import { s2t } from '../core/s2t.js';
import { ask, menu, popover } from '../core/ui.js';
import {
  ACTIVE, RUNNING, btn, txt, show, setBadge, stateText, badgeClass, wsName, jobTitle, sizeText, jobPart, stageText, previewText,
  canResume, setPoster, hoverPlay, posterClicks, openViewer, emptyBox, downloadLink, openHash, when, tookText,
} from '../records/common.js';
import { run, cancelJob, jobMenu, rerun, resume, joinJob } from '../records/actions.js';
import { mountTasks } from '../records/join.js';
import { notifyPrefs, notifyBlocked, setNotify, setSound } from '../records/notify.js';
import { livePreview } from '../records/live.js';
import { openCompare } from '../records/compare.js';
import { pickJob } from '../records/picker.js';

export function mount(el) {
  const root = h('div', { class: 'rc rc-jobs' });
  const head = h('div', null, h('h1', { class: 'vh' }, t('records.jobs.title')), h('p', { class: 'vs' }, t('records.jobs.sub')));
  const stopAll = btn(t('records.stop_all'), { icon: 'stop', onclick: askStop });
  const clearDone = btn(t('records.clear_done'), { icon: 'check', onclick: () => run(() => post('/api/jobs/clear', {})) });
  const bell = btn(t('records.notify.title'), { icon: 'bell', onclick: () => popover(bell, notifyBox()) });
  const count = h('span', { class: 'status', role: 'status' });
  const hint = h('div', { class: 'rc-note', role: 'status' });
  const active = h('div', { class: 'rc-active' });
  const waitHead = h('div', { class: 'rc-sec' });
  const waiting = h('ol', { class: 'rc-wait' });
  const doneHead = h('div', { class: 'rc-sec' });
  const done = h('div', { class: 'rc-grid' });
  const none = h('div', null);
  const tasks = h('div', null);
  root.append(head, h('div', { class: 'panel' }, h('div', { class: 'row rc-tools' }, stopAll, clearDone, bell, count), hint, active, waitHead, waiting, none), tasks,
    h('div', { class: 'panel rc-donebox' }, doneHead, done));
  el.append(root);
  const taskBox = mountTasks(tasks);
  const live = new Map();

  async function askStop() {
    const n = [...(sget('jobs') || new Map()).values()].filter((r) => r.in_queue !== false && ACTIVE.has(r.state)).length;
    const r = await ask({
      title: t('records.stop_all'), body: t('records.stop_all_body', { n }),
      buttons: [{ id: 'no', label: t('records.cancel'), kind: 'ghost' }, { id: 'go', label: t('records.stop_all'), kind: 'danger' }],
    });
    if (r && r.id === 'go') run(() => post('/api/jobs/cancel_all', {}));
  }

  function notifyBox() {
    const prefs = notifyPrefs();
    const why = notifyBlocked();
    const line = (label, checked, disabled, onchange, note) => {
      const input = h('input', { type: 'checkbox', checked, disabled });
      input.addEventListener('change', async () => { if ((await onchange(input.checked)) === false) input.checked = !input.checked; });
      return h('label', { class: 'rc-check' }, input, h('span', null, label, note ? h('small', null, note) : null));
    };
    return h('div', { class: 'rc rc-pop' },
      line(t('records.notify.sound'), prefs.sound, false, setSound),
      line(t('records.notify.system'), prefs.notify && !why, !!why, setNotify, why || t('records.notify.system_hint')),
      h('p', { class: 'hint' }, t('records.notify.device')));
  }

  // ---- big card of the active job
  function makeBig(row) {
    const e = {
      pic: h('div', { class: 'rc-pic-box' }), title: h('a', { class: 'rc-title' }), badge: h('span', { class: 'badge' }), sub: h('span', { class: 'rc-sub' }),
      stage: h('div', { class: 'rc-stage' }), bar: h('div', { class: 'bar', role: 'progressbar', 'aria-valuemin': '0', 'aria-valuemax': '100' }, h('i')),
      time: h('div', { class: 'rc-sub' }), pv: h('div', { class: 'rc-pv' }), blocks: h('div', { class: 'rc-blocks' }), acts: h('div', { class: 'rc-acts' }),
    };
    e.stop = btn(t('records.cancel'), { icon: 'stop', onclick: () => { e.stop.disabled = true; cancelJob(row.id).then((r) => { if (!r) e.stop.disabled = false; }); } });
    e.acts.append(e.stop, btn(t('records.detail'), { icon: 'list', onclick: () => openHash('history', row.id) }));
    const card = h('article', { class: 'rc-big' }, e.pic, h('div', { class: 'rc-meta' }, e.title, h('div', { class: 'rc-line' }, e.badge, e.sub), e.stage, e.bar, e.time, e.blocks), e.acts);
    e.pic.append(e.pv);
    card.rc = e;
    return card;
  }
  function fillBig(card, row) {
    const e = card.rc;
    const p = row.progress;
    txt(e.title, jobTitle(row));
    e.title.href = `#/history/${row.id}`;
    setBadge(e.badge, row);
    txt(e.sub, [wsName(row.ws), row.seed != null ? t('records.seed_n', { n: row.seed }) : '', ...sizeText(row)].filter(Boolean).join(' · '));
    const detail = p && p.detail ? s2t(p.detail) : '';
    const steps = p && p.steps ? t('records.stage_n', { n: p.step, total: p.steps }) : '';
    txt(e.stage, [stageText(row) || (row.wait ? '' : stateText(row)), detail, steps].filter(Boolean).join(' · '));
    const part = jobPart(row);
    e.bar.classList.toggle('wait', part == null);
    e.bar.firstElementChild.style.width = part == null ? '' : `${(part * 100).toFixed(1)}%`;
    if (part == null) e.bar.removeAttribute('aria-valuenow'); else e.bar.setAttribute('aria-valuenow', Math.round(part * 100));
    e.bar.setAttribute('aria-label', jobTitle(row));
    card.dataset.started = row.started || '';
    card.dataset.eta = p && p.eta_s != null ? Math.round(p.eta_s) : '';
    card.dataset.etaAt = Date.now();
    clock(card, part);
    drawBlocks(e.blocks, row);
    const pt = previewText(row);
    txt(e.pv, pt);
    show(e.pv, !!pt);
    e.stop.disabled = !!row.cancel || row.state === 'submitting';
    e.stop.title = row.cancel ? t('records.state.canceling') : '';
    let feed = live.get(row.id);
    if (!feed) { feed = livePreview(e.pic); live.set(row.id, feed); }
    const pv = p && p.preview;
    if (pv && pv.state === 'live') feed.set(row.id, pv.tick);
    else if (!feed.on()) setPoster(e.pic, (p && p.white) || row.final || row.thumb, {});
  }
  function drawBlocks(box, row) {
    show(box, row.blocks > 1);
    if (!(row.blocks > 1)) return;
    const done = new Set(row.done_blocks || []);
    const now = row.progress && row.progress.block;
    const picks = row.picks && row.picks.length ? row.picks : Array.from({ length: row.blocks }, (_, i) => i + 1);
    const sig = `${[...done]}|${now}|${picks}`;
    if (box.dataset.sig === sig) return;
    box.dataset.sig = sig;
    clear(box);
    box.append(h('span', null, t('records.blocks_done', { n: done.size, total: row.blocks })));
    for (const n of picks.slice(0, 60)) {
      box.append(h('i', { class: done.has(n) ? 'ok' : n === now ? 'now' : '', title: t('records.block_n', { n }) }, String(n)));
    }
  }
  function clock(card, part) {
    const from = Number(card.dataset.started);
    const out = [];
    if (from) out.push(t('records.elapsed', { time: fmtDur((Date.now() - from) / 1000) }));
    const eta = card.dataset.eta === '' ? null : Number(card.dataset.eta) - (Date.now() - Number(card.dataset.etaAt)) / 1000;
    if (eta != null && eta > 0) out.push(t('records.eta', { time: fmtDur(eta) }));
    const p = part === undefined ? Number(card.rc.bar.getAttribute('aria-valuenow')) / 100 : part;
    if (p) out.unshift(`${Math.round(p * 100)}%`);
    txt(card.rc.time, out.join(' · '));
  }

  // ---- waiting rows
  let drag = '';
  function makeWait(row) {
    const e = { n: h('span', { class: 'rc-clip-n' }), pic: h('span', { class: 'rc-clip-p' }), title: h('a', { class: 'rc-title', draggable: false }), badge: h('span', { class: 'badge' }), sub: h('span', { class: 'rc-sub' }) };
    e.up = btn(t('records.up'), { icon: 'up', only: true, onclick: () => shift(row.id, -1) });
    e.down = btn(t('records.down'), { icon: 'down', only: true, onclick: () => shift(row.id, 1) });
    e.stop = btn(t('records.cancel'), { icon: 'x', only: true, onclick: () => { e.stop.disabled = true; cancelJob(row.id).then((r) => { if (!r) e.stop.disabled = false; }); } });
    const li = h('li', { class: 'rc-clip' }, e.n, e.pic, h('span', { class: 'rc-clip-m' }, e.title, h('span', { class: 'rc-line' }, e.badge, e.sub)), e.up, e.down, e.stop);
    li.rc = e;
    li.dataset.id = row.id;
    li.draggable = true;
    li.addEventListener('dragstart', (ev) => { drag = row.id; ev.dataTransfer.setData('text/x-rc-job', row.id); ev.dataTransfer.effectAllowed = 'move'; li.classList.add('rc-drag'); });
    li.addEventListener('dragend', () => { drag = ''; li.classList.remove('rc-drag'); });
    li.addEventListener('dragover', (ev) => { if (drag && drag !== row.id) { ev.preventDefault(); li.classList.add('rc-over'); } });
    li.addEventListener('dragleave', () => li.classList.remove('rc-over'));
    li.addEventListener('drop', (ev) => {
      li.classList.remove('rc-over');
      if (!drag || drag === row.id) return;
      ev.preventDefault();
      const ids = waitIds();
      const from = ids.indexOf(drag);
      const to = ids.indexOf(row.id);
      place(drag, from < to ? ids[to + 1] || null : row.id);
    });
    return li;
  }
  function waitIds() { return split().waiting.map((r) => r.id); }
  function shift(id, d) {
    const ids = waitIds();
    const i = ids.indexOf(id);
    if (i < 0 || i + d < 0 || i + d >= ids.length) return;
    place(id, d < 0 ? ids[i - 1] : ids[i + 2] || null).then(() => {
      const li = [...waiting.children].find((x) => x.dataset.id === id);
      if (!li) return;
      const b = d < 0 ? li.rc.up : li.rc.down;
      (b.disabled ? (d < 0 ? li.rc.down : li.rc.up) : b).focus();
    });
  }
  async function place(id, before) {
    const res = await run(() => post(`/api/jobs/${id}/move`, { before }));
    if (res && res.order) sset('order', res.order);
  }

  // ---- finished cards
  function makeDone(row) {
    let cur = row;
    const e = {
      pic: h('div', { class: 'rc-poster', tabindex: '0', role: 'button' }), tag: h('span', { class: 'rc-tag' }), dot: h('i', { class: 'rc-dot' }),
      cap: h('a', { class: 'rc-cap' }), sub: h('div', { class: 'rc-cap2' }), err: h('div', { class: 'rc-err' }), foot: h('div', { class: 'rc-foot2' }),
    };
    const play = (full) => (cur.final ? openViewer([{ file: cur.final, title: jobTitle(cur), sub: sizeText(cur).join(' · '), name: `${jobTitle(cur)}.mp4` }], 0, { fullscreen: full }) : openHash('history', cur.id));
    const playBtn = btn(t('records.play'), { icon: 'play', only: true, kind: '', onclick: () => play(false) });
    playBtn.classList.add('rc-play');
    e.play = playBtn;
    e.pic.append(e.tag, e.dot, playBtn);
    posterClicks(e.pic, { open: () => openHash('history', cur.id), play });
    e.pic.addEventListener('keydown', (ev) => { if (ev.target === e.pic && (ev.key === 'Enter' || ev.key === ' ')) { ev.preventDefault(); openHash('history', cur.id); } });
    hoverPlay(e.pic, () => cur.final);
    const card = h('article', { class: 'rc-card' }, e.pic, e.cap, e.sub, e.err, e.foot);
    card.rc = e;
    card.set = (r) => { cur = r; };
    return card;
  }
  function fillDone(card, row) {
    const e = card.rc;
    card.set(row);
    setPoster(e.pic, row.thumb || row.final, {});
    e.pic.setAttribute('aria-label', jobTitle(row));
    show(e.play, !!row.final);
    txt(e.tag, `${stateText(row)} · ${wsName(row.ws)}`);
    e.dot.className = `rc-dot ${badgeClass(row)}`;
    txt(e.cap, jobTitle(row));
    e.cap.href = `#/history/${row.id}`;
    e.cap.title = jobTitle(row);
    txt(e.sub, [when(row.ended || row.created), ...sizeText(row).slice(0, 1), tookText(row)].filter(Boolean).join(' · '));
    const err = row.error ? row.error.title || row.error.code : row.film_state === 'error' ? t('records.film_failed') : '';
    txt(e.err, err);
    show(e.err, !!err);
    const sig = JSON.stringify([row.state, row.next, row.final, row.film_state, row.fav, row.done_blocks]);
    if (e.foot.dataset.sig === sig) return;
    e.foot.dataset.sig = sig;
    const had = e.foot.contains(document.activeElement);
    clear(e.foot);
    if (canResume(row)) e.foot.append(btn(t('records.resume'), { icon: 'play', title: t('records.resume_at', { n: row.next }), onclick: () => resume(row.id) }));
    else if (row.film_state === 'error') e.foot.append(btn(t('records.join_short'), { icon: 'join', title: t('records.join_own'), onclick: () => joinJob(row.id) }));
    else if (row.state === 'error' || row.state === 'canceled') e.foot.append(btn(t('records.again_short'), { icon: 'refresh', title: t('records.again'), onclick: () => rerun(row.id, row.state === 'error' ? 'same' : 'new') }));
    e.foot.append(h('span', { class: 'rc-gap' }));
    if (row.final) e.foot.append(downloadLink(row.final, `${jobTitle(row)}.${row.final.path.split('.').pop()}`, { only: true }));
    const more = btn(t('records.menu'), { icon: 'more', only: true, onclick: () => menu(more, jobMenu(row, { onCompare: compareWith }).filter((m) => m.id !== 'del')) });
    e.foot.append(more, btn(t('records.hide'), { icon: 'x', only: true, onclick: () => run(() => del(`/api/jobs/${row.id}`)) }));
    if (had) e.foot.querySelector('button,a')?.focus();
  }
  async function compareWith(row) {
    const id = await pickJob({ title: t('records.pick_other'), exclude: row.id });
    if (id) openCompare(row.id, id);
  }

  // ---- whole view
  function split() {
    const map = sget('jobs') || new Map();
    const order = sget('order') || [];
    const pos = new Map(order.map((id, i) => [id, i]));
    const rows = [...map.values()].filter((r) => r.in_queue !== false);
    const place2 = (r) => (pos.has(r.id) ? pos.get(r.id) : 1e9);
    return {
      running: rows.filter((r) => RUNNING.has(r.state)).sort((a, b) => (a.started || a.created) - (b.started || b.created)),
      waiting: rows.filter((r) => r.state === 'queued').sort((a, b) => place2(a) - place2(b) || a.created - b.created),
      finished: rows.filter((r) => !ACTIVE.has(r.state)).sort((a, b) => (b.ended || b.created) - (a.ended || a.created)).slice(0, 100),
    };
  }
  function draw() {
    const jobs = sget('jobs');
    const { running, waiting: wait, finished } = split();
    const status = sget('status') || {};
    keyed(active, running, (r) => r.id, makeBig, fillBig);
    for (const [id, feed] of live) if (!running.some((r) => r.id === id)) { feed.stop(); live.delete(id); }
    keyed(waiting, wait, (r) => r.id, makeWait, (li, r) => {
      const e = li.rc;
      const i = wait.indexOf(r);
      txt(e.n, i + 1);
      setPoster(e.pic, r.thumb, { w: 160 });
      txt(e.title, jobTitle(r));
      e.title.href = `#/history/${r.id}`;
      setBadge(e.badge, r);
      txt(e.sub, [wsName(r.ws), r.blocks > 1 ? t('records.n_blocks', { n: r.blocks }) : '', ...sizeText(r)].filter(Boolean).join(' · '));
      e.up.disabled = i === 0;
      e.down.disabled = i === wait.length - 1;
      e.stop.disabled = !!r.cancel;
    });
    keyed(done, finished, (r) => r.id, makeDone, fillDone);
    show(waitHead, wait.length > 0);
    txt(waitHead, t('records.waiting_head', { n: wait.length }));
    show(done.parentElement, finished.length > 0);
    txt(doneHead, t(matchMedia('(hover: none)').matches ? 'records.done_head_touch' : 'records.done_head', { n: finished.length }));
    stopAll.disabled = !running.length && !wait.length;
    stopAll.title = stopAll.disabled ? t('records.nothing_active') : '';
    clearDone.disabled = !finished.length;
    clearDone.title = clearDone.disabled ? t('records.nothing_done') : '';
    txt(count, t('records.count', { all: running.length + wait.length + finished.length, run: running.length, wait: wait.length }));
    const lines = [];
    if (sget('online') === false) lines.length = 0;                       // the strip above the page says it
    else if (status.comfy && !status.comfy.online) lines.push(t('records.comfy_offline'));
    else if (status.comfy && status.comfy.foreign > 0) lines.push(t('records.foreign', { n: status.comfy.foreign }));
    txt(hint, lines.join(' '));
    show(hint, lines.length > 0);
    clear(none);
    if (!jobs) none.append(h('p', { class: 'hint' }, t('records.loading')));
    else if (!running.length && !wait.length) {
      none.append(emptyBox('list', t('records.jobs.empty'), t('records.jobs.empty_hint'), btn(t('records.go_generate'), { kind: '', onclick: () => openHash('gen', 'multi') })));
    }
  }

  draw();
  const offs = ['jobs', 'order', 'status', 'online'].map((k) => son(k, draw));
  const timer = setInterval(() => { for (const c of active.children) clock(c); }, 1000);
  return {
    unmount() {
      clearInterval(timer);
      offs.forEach((off) => off());
      live.forEach((feed) => feed.stop());
      taskBox.unmount();
      root.remove();
    },
  };
}
