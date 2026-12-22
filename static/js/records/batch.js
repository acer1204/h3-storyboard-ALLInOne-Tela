// 生成清單: frozen drafts of one workspace, written by the AI and sent together.
import { get as sget, on as son } from '../core/store.js';
import { get, post, put } from '../core/api.js';
import * as events from '../core/events.js';
import * as draft from '../core/draft.js';
import { h, clear, keyed, debounce } from '../core/dom.js';
import { t } from '../core/i18n.js';
import { s2t } from '../core/s2t.js';
import { toast, ask, menu, busy } from '../core/ui.js';
import {
  btn, chips, txt, show, setPoster, setBadge, issueList, findingList, emptyBox, errorBox, loadingBox, fail, withConfirm, wsName, openHash, errText, nat, issueText,
} from './common.js';
import { run } from './actions.js';

const STATES = ['pending', 'writing', 'ok', 'warn', 'fail', 'sent'];
const TONE = { pending: 'b-mut', writing: 'b-run', ok: 'b-ok', warn: 'b-warn', fail: 'b-err', sent: 'b-ok' };
const live = new Set();

/** Freezes the present form of a workspace as a new card of the list. Resolves to the Item or null. */
export async function addToBatch(ws) {
  const d = draft.get(ws);
  if (!d) return null;
  const items = await add(ws, [structuredClone(d)]);
  if (items) toast(t('records.batch.added', { ws: wsName(ws) }), { kind: 'ok' });
  return items ? items[0] : null;
}

/** 一鍵全自動 for the present form: add, write, check and send without further clicks. */
export async function autoRun(ws) {
  const item = await addToBatch(ws);
  return item ? write([item.id], true) : null;
}

async function add(ws, drafts) {
  const res = await run(() => post('/api/items', { drafts }));
  if (!res) return null;
  live.forEach((b) => b.ws === ws && b.take(res.items));
  return res.items;
}

/** Shows what the server refused; asks once for the points that only need a confirmation. */
async function sendList(path, ids, extra = {}) {
  let confirm = [];
  let todo = ids;
  let good = 0;
  for (;;) {
    let res;
    try {
      res = await withConfirm((c) => post(path, { ids: todo, ...extra, confirm: [...new Set([...confirm, ...c])] }));
    } catch (e) { fail(e); return good; }
    if (!res) return good;
    good += (res.sent || res.jobs || []).length;
    const bad = res.failed || [];
    const soft = bad.filter((f) => (f.issues || []).length && f.issues.every((i) => i.level !== 'block') && f.issues.some((i) => i.level === 'confirm' && !confirm.includes(i.code)));
    const hard = bad.filter((f) => !soft.includes(f));
    if (hard.length) {
      const first = hard[0];
      const why = (first.issues || []).find((i) => i.level === 'block');
      toast(t('records.batch.refused', { n: hard.length, why: why ? issueText(why) : textOf(first.error) }), { kind: 'warn', ms: 9000 });
    }
    if (!soft.length) return good;
    const issues = [];
    for (const f of soft) for (const i of f.issues) if (i.level === 'confirm' && !issues.some((x) => x.code === i.code)) issues.push(i);
    const r = await ask({
      title: t('records.confirm.title'),
      body: h('div', null, h('p', null, t('records.batch.confirm', { n: soft.length })), issueList(issues)),
      buttons: [{ id: 'no', label: t('records.cancel'), kind: 'ghost' }, { id: 'go', label: t('records.confirm.go'), kind: 'primary' }],
    });
    if (!r || r.id !== 'go') return good;
    confirm = [...new Set([...confirm, ...issues.map((i) => i.code)])];
    todo = soft.map((f) => f.item);
  }
}

function textOf(e) {
  if (!e) return '';
  return typeof e === 'string' ? s2t(e) : errText(e);
}

async function write(ids, auto) {
  const n = await sendList('/api/items/write', ids, { auto });
  if (n) toast(t(auto ? 'records.batch.auto_started' : 'records.batch.write_started', { n }), { kind: 'ok' });
  return n;
}

/** Length of a card; "length follows video 1" counts the chosen part of the video. */
function lengthText(d) {
  const f = d.form, v = d.cards?.['video:1'];
  if (f.follow && v && (f.mode === 'multi' || f.mode === 'replace')) {
    const n = ((v.trim?.[1] || v.info?.duration || 0) - (v.trim?.[0] || 0));
    if (n > 0) return t('records.sec', { n: Math.round(n * 100) / 100 });
  }
  return f.seconds ? t('records.sec', { n: f.seconds }) : '';
}

export function mountBatch(el, { ws }) {
  const items = new Map();
  const ticks = new Set();
  let filter = 'all';
  let loaded = false;
  let error = null;
  let dead = false;

  const title = h('h3', null, t('records.batch.title'));
  const count = h('span', { class: 'status', role: 'status' });
  const all = h('input', { type: 'checkbox', 'aria-label': t('records.select_all') });
  const allBox = h('label', { class: 'rc-check rc-all' }, all, h('span', null, t('records.select_all')));
  const bar = chips((id) => { filter = id; draw(); }, t('records.batch.filter'));
  const bWrite = btn(t('records.batch.write'), { icon: 'magic', onclick: () => busy(bWrite, act((ids) => write(ids, false), ['pending', 'ok', 'warn', 'fail'])).then(draw) });
  const bSend = btn(t('records.batch.send'), { icon: 'send', kind: 'mini', onclick: () => busy(bSend, act(send, ['pending', 'ok', 'warn', 'fail'])).then(draw) });
  const bAuto = btn(t('records.batch.auto'), { icon: 'auto', title: t('records.batch.auto_hint'), onclick: () => busy(bAuto, act((ids) => write(ids, true), ['pending', 'ok', 'warn', 'fail'])).then(draw) });
  const bStop = btn(t('records.batch.stop'), { icon: 'stop', onclick: () => run(() => post('/api/items/stop', { ws })) });
  const bMore = btn(t('records.menu'), { icon: 'more', only: true, onclick: () => menu(bMore, moreItems()) });
  const list = h('div', { class: 'rc-items' });
  const state = h('div', null);
  const root = h('section', { class: 'panel rc rc-batch' },
    h('div', { class: 'row rc-head2' }, title, count, h('span', { class: 'rc-gap' }), bMore),
    h('div', { class: 'row rc-tools' }, allBox, bWrite, bSend, bAuto, bStop), bar.el, state, list);
  root.setAttribute('aria-label', t('records.batch.title'));
  el.append(root);

  const api = { ws, take };
  live.add(api);

  function take(rows) {
    for (const it of rows) put1(it);
    draw();
  }
  function put1(it) {
    const old = items.get(it.id);
    if (old && old.rev > it.rev) return;
    items.set(it.id, { ...old, ...it, draft: it.draft || (old && old.draft) });
  }
  async function load() {
    try {
      const res = await get(`/api/items?ws=${encodeURIComponent(ws)}`);
      if (dead) return;
      const ids = new Set(res.items.map((x) => x.id));
      for (const id of [...items.keys()]) if (!ids.has(id)) { items.delete(id); ticks.delete(id); }
      const order = new Map();
      for (const it of res.items) { put1(it); order.set(it.id, items.get(it.id)); }
      items.clear();
      for (const [id, it] of order) items.set(id, it);
      loaded = true;
      error = null;
    } catch (e) {
      if (dead) return;
      error = e;
    }
    draw();
  }
  const reload = debounce(load, 250);

  function sorted() { return [...items.values()].sort((a, b) => a.created - b.created); }
  function shown() { return sorted().filter((x) => filter === 'all' || x.state === filter || (x.state === 'writing')); }
  function act(fn, states) {
    const ids = sorted().filter((x) => ticks.has(x.id) && states.includes(x.state)).map((x) => x.id);
    if (!ids.length) { toast(t('records.batch.nothing'), { kind: 'warn' }); return Promise.resolve(); }
    return flushAll().then(() => fn(ids));
  }
  async function send(ids) {
    const n = await sendList('/api/items/send', ids);
    if (n) toast(t('records.batch.sent', { n }), { kind: 'ok', action: { label: t('records.show_queue'), run: () => openHash('jobs') } });
  }
  function moreItems() {
    const n = items.size;
    const why = n ? '' : t('records.batch.empty');
    const out = [];
    if (ws !== 't2v') out.push({ id: 'many', label: t('records.batch.many'), icon: 'image', run: many });
    out.push(
      { id: 'json', label: t('records.batch.json'), icon: 'download', disabled: !n, why, run: () => save('json') },
      { id: 'txt', label: t('records.batch.txt'), icon: 'download', disabled: !n, why, run: () => save('txt') },
      null,
      { id: 'sent', label: t('records.batch.clear_sent'), icon: 'check', disabled: !sorted().some((x) => x.state === 'sent'), why: t('records.batch.none_sent'), run: () => wipe({ ws, states: ['sent'] }, 0) },
      { id: 'all', label: t('records.batch.clear'), icon: 'trash', danger: true, disabled: !n, why, run: () => wipe({ ws, states: STATES.filter((s) => s !== 'writing') }, n) },
    );
    return out;
  }
  async function wipe(body, n) {
    if (n) {
      const r = await ask({ title: t('records.batch.clear'), body: t('records.batch.clear_body', { n, ws: wsName(ws) }), buttons: [{ id: 'no', label: t('records.cancel'), kind: 'ghost' }, { id: 'go', label: t('records.batch.clear'), kind: 'danger' }] });
      if (!r || r.id !== 'go') return;
    }
    const res = await run(() => post('/api/items/delete', body));
    if (res) gone(res.ids || []);
  }
  function gone(ids) {
    for (const id of ids) { items.delete(id); ticks.delete(id); }
    draw();
  }
  function save(fmt) {
    const a = h('a', { href: `/api/items/export?ws=${encodeURIComponent(ws)}&fmt=${fmt}` });
    a.setAttribute('download', '');
    document.body.append(a);
    a.click();
    a.remove();
  }
  /** One card per chosen picture; everything else comes from the present form. */
  async function many() {
    const { pick } = await import('./picker.js');
    const files = (await pick({ kinds: ['image'], multi: true, from: ['assets', 'output'] })).sort((a, b) => nat(a.name, b.name));
    if (!files.length) return;
    const base = structuredClone(draft.get(ws));
    const slot = ws === 'fl' ? `image:${base.form.first || 1}` : 'image:1';
    const old = base.cards[slot] || {};
    const drafts = files.slice(0, 50).map((f) => {
      const d = structuredClone(base);
      d.cards[slot] = { file: f.file, name: f.name, info: f.info, trim: [0, 0], opts: null, role: old.role || '', person: old.person || '', desc: '', no_bg: !!old.no_bg, gone: false };
      if (d.form.looks) delete d.form.looks[slot.split(':')[1]];
      d.title = f.name.replace(/\.[^.]+$/, '');
      return d;
    });
    if (files.length > 50) toast(t('records.batch.max'), { kind: 'warn' });
    const got = await add(ws, drafts);
    if (got) toast(t('records.batch.added_n', { n: got.length }), { kind: 'ok' });
  }

  // ---- one card
  const dirty = new Map();
  function flushAll() { return Promise.all([...dirty.values()].map((f) => f())); }

  function make(item) {
    const id = item.id;
    const e = {
      tick: h('input', { type: 'checkbox', 'aria-label': t('records.select') }), pics: h('div', { class: 'rc-item-p' }), name: h('b', { class: 'rc-title' }), badge: h('span', { class: 'badge' }),
      job: h('a', { class: 'badge' }), sub: h('div', { class: 'rc-sub' }), notes: h('div', null), wish: h('textarea', { class: 'area rc-text', rows: 2, placeholder: t('records.batch.wish_ph') }),
      prompt: h('textarea', { class: 'area rc-text rc-prompt', rows: 5, spellcheck: false, placeholder: t('records.batch.no_prompt') }), more: h('details', { class: 'rc-det' }), saved: h('small', { class: 'rc-saved', role: 'status' }), size: h('span', null),
    };
    e.more.append(h('summary', null, t('records.prompt'), e.size), e.prompt);
    e.wish.setAttribute('aria-label', t('records.batch.wish'));
    e.prompt.setAttribute('aria-label', t('records.prompt'));
    e.edit = btn(t('records.batch.edit'), { icon: 'edit', title: t('records.batch.edit_hint'), only: true, onclick: () => back(id) });
    e.del = btn(t('records.delete'), { icon: 'x', only: true, onclick: () => run(async () => { const r = await post('/api/items/delete', { ids: [id] }); gone(r.ids || []); }) });
    e.go = btn(t('records.batch.send_one'), { icon: 'send', onclick: () => busy(e.go, flushAll().then(() => send([id]))).then(draw) });
    e.ai = btn(t('records.batch.write_one'), { icon: 'magic', onclick: () => busy(e.ai, flushAll().then(() => write([id], false))).then(draw) });
    e.tick.addEventListener('change', () => { if (e.tick.checked) ticks.add(id); else ticks.delete(id); draw(); });

    const store = async () => {
      later.cancel();
      const it = items.get(id);
      if (!it || !dirty.has(id)) return;
      const d = structuredClone(it.draft);
      d.ai = { ...d.ai, wish: e.wish.value };
      d.form = { ...d.form, prompt: e.prompt.value };
      dirty.delete(id);
      txt(e.saved, t('records.saving'));
      try {
        const res = await put(`/api/items/${id}`, { base_rev: it.rev, draft: d, title: it.title });
        put1(res);
        txt(e.saved, t('records.saved'));
        setTimeout(() => { if (e.saved.textContent === t('records.saved')) txt(e.saved, ''); }, 1800);
      } catch (err) {
        if (err.code === 'conflict' && err.details.current) { put1(err.details.current); toast(t('records.batch.conflict'), { kind: 'warn' }); txt(e.saved, ''); } else {
          dirty.set(id, store);
          txt(e.saved, t('records.not_saved'));
          fail(err);
        }
      }
      draw();
    };
    const later = debounce(store, 900);
    for (const a of [e.wish, e.prompt]) {
      a.addEventListener('input', () => { dirty.set(id, store); txt(e.saved, t('records.not_saved')); later(); });
      a.addEventListener('blur', () => { if (dirty.has(id)) store(); });
      a.addEventListener('keydown', (ev) => { if (ev.key === 'Enter' && ev.ctrlKey) ev.stopPropagation(); });
    }
    const card = h('article', { class: 'rc-item' }, h('div', { class: 'rc-item-l' }, e.pics),
      h('div', { class: 'rc-meta' },
        h('div', { class: 'rc-line' }, h('label', { class: 'rc-tickbox' }, e.tick), e.badge, e.job, e.name, h('span', { class: 'rc-gap' }), e.saved, e.edit, e.del),
        e.sub, e.notes, e.wish, e.more, h('div', { class: 'row rc-acts' }, e.ai, e.go)));
    card.rc = e;
    return card;
  }
  function fill(card, it) {
    const e = card.rc;
    const d = it.draft;
    const lock = it.state === 'writing' || it.state === 'sent';
    e.tick.checked = ticks.has(it.id);
    e.badge.className = `badge ${TONE[it.state] || 'b-mut'}`;
    txt(e.badge, writingText(it));
    const job = (it.jobs || []).length && (sget('jobs') || new Map()).get(it.jobs[it.jobs.length - 1]);
    show(e.job, !!job);
    if (job) { setBadge(e.job, job); e.job.href = `#/history/${job.id}`; }
    txt(e.name, it.title || (d && d.title) || t('records.batch.card_n', { n: sorted().findIndex((x) => x.id === it.id) + 1 }));
    card.classList.toggle('rc-locked', lock);
    if (d) {
      const f = d.form;
      txt(e.sub, [lengthText(d), f.ratio === 'custom' ? `${f.cw}×${f.ch}` : f.ratio === 'auto' ? t('records.ratio_auto') : f.ratio, d.seed && d.seed.mode === 'fixed' ? t('records.seed_n', { n: d.seed.value }) : t('records.seed_random'),
        (d.loras || []).filter((l) => l.on).length ? t('records.n_loras', { n: d.loras.filter((l) => l.on).length }) : ''].filter(Boolean).join(' · '));
      const keys = Object.keys(d.cards || {}).sort(nat).slice(0, 6);
      const sig = JSON.stringify(keys.map((k) => [k, d.cards[k].file, d.cards[k].gone]));
      if (e.pics.dataset.sig !== sig) {
        e.pics.dataset.sig = sig;
        clear(e.pics);
        for (const k of keys) {
          const p = h('span', { class: 'rc-mini', title: d.cards[k].name });
          setPoster(p, d.cards[k].file, { kind: k.split(':')[0], w: 160, gone: d.cards[k].gone });
          e.pics.append(p);
        }
        e.pics.classList.toggle('one', keys.length === 1);
        if (!keys.length) { const p = h('span', { class: 'rc-mini rc-textmini' }, wsName(ws)); e.pics.append(p); e.pics.classList.add('one'); }
      }
      if (!dirty.has(it.id)) {
        if (document.activeElement !== e.wish && e.wish.value !== d.ai.wish) e.wish.value = d.ai.wish || '';
        if (document.activeElement !== e.prompt && e.prompt.value !== f.prompt) e.prompt.value = f.prompt || '';
      }
      txt(e.size, f.prompt ? t('records.chars', { n: f.prompt.length }) : t('records.batch.no_prompt_short'));
    }
    e.wish.readOnly = lock;
    e.prompt.readOnly = lock;
    const sig = JSON.stringify([it.findings, it.issues, it.error]);
    if (e.notes.dataset.sig !== sig) {
      e.notes.dataset.sig = sig;
      clear(e.notes);
      if (it.error) e.notes.append(h('p', { class: 'rc-err' }, s2t(it.error)));
      if ((it.issues || []).length) e.notes.append(issueList(it.issues));
      if ((it.findings || []).length) e.notes.append(findingList(it.findings));
    }
    const off = sget('online') === false;
    e.ai.disabled = lock || off;
    e.go.disabled = lock || off;
    e.go.title = it.state === 'sent' ? t('records.batch.is_sent') : it.state === 'writing' ? t('records.batch.is_writing') : off ? t('records.server_offline') : '';
    e.ai.title = e.go.title;
    e.edit.disabled = it.state === 'writing' || !d;
    e.del.disabled = it.state === 'writing';
  }
  function writingText(it) {
    if (it.state === 'writing') {
      const p = (sget('promptJobs') || new Map()).get(it.prompt_job);
      if (p && p.state === 'waiting_gpu') return t('records.batch.wait_gpu');
      if (p && p.step_label) return `${t('records.item.writing')} · ${s2t(p.step_label)}`;
    }
    return t(`records.item.${it.state}`);
  }
  /** Moves the card back into the form; the form of before can be brought back. */
  async function back(id) {
    await flushAll();
    const it = items.get(id);
    if (!it) return;
    const before = draft.get(ws);
    draft.replace(ws, structuredClone(it.draft), 'batch');
    const res = await run(() => post('/api/items/delete', { ids: [id] }));
    if (res) gone([id]);
    toast(t('records.batch.moved'), {
      kind: 'ok', ms: 10000,
      action: { label: t('records.undo'), run: () => { draft.replace(ws, before, 'undo'); add(ws, [it.draft]); } },
    });
    window.scrollTo({ top: 0, behavior: 'smooth' });
  }

  function draw() {
    if (dead) return;
    const rows = shown();
    const every = sorted();
    for (const id of [...ticks]) if (!items.has(id)) ticks.delete(id);
    const n = (s) => every.filter((x) => x.state === s).length;
    bar.set([{ id: 'all', label: t('records.all'), n: every.length }, ...STATES.filter((s) => n(s) || s === filter).map((s) => ({ id: s, label: t(`records.item.${s}`), n: n(s) }))], filter);
    show(bar.el, every.length > 0);
    const picked = every.filter((x) => ticks.has(x.id) && x.state !== 'sent' && x.state !== 'writing').length;
    txt(count, every.length ? t('records.batch.count', { n: every.length, sel: ticks.size }) : '');
    all.checked = rows.length > 0 && rows.every((x) => ticks.has(x.id));
    all.indeterminate = !all.checked && rows.some((x) => ticks.has(x.id));
    all.disabled = !rows.length;
    const off = sget('online') === false;
    for (const b of [bWrite, bSend, bAuto]) {
      if (b.classList.contains('busy')) continue;
      b.disabled = !picked || off;
      b.title = off ? t('records.server_offline') : !picked ? t('records.batch.tick_first') : b === bAuto ? t('records.batch.auto_hint') : '';
    }
    show(bStop, n('writing') > 0);
    for (const b of [allBox, bWrite, bSend, bAuto]) show(b, every.length > 0);
    keyed(list, rows, (x) => x.id, make, fill);
    clear(state);
    if (error) state.append(errorBox(error, load));
    else if (!loaded) state.append(loadingBox());
    else if (!every.length) state.append(emptyBox('addlist', t('records.batch.empty'), t('records.batch.empty_hint'), ws === 't2v' ? '' : btn(t('records.batch.many'), { icon: 'image', onclick: many })));
    else if (!rows.length) state.append(h('p', { class: 'hint' }, t('records.none_filter')));
  }
  all.addEventListener('change', () => { for (const x of shown()) if (all.checked) ticks.add(x.id); else ticks.delete(x.id); draw(); });

  draw();
  load();
  const offs = [
    events.on('item', (it) => {
      if (it.ws !== ws) return;
      const old = items.get(it.id);
      if (old && old.rev === it.rev && old.state === it.state) return;
      if (old && old.rev <= it.rev) items.set(it.id, { ...old, ...it, rev: old.rev, draft: old.draft });
      draw();
      reload();
    }),
    events.on('item_gone', (d) => { if (!d.ws || d.ws === ws) gone([d.id]); }),
    events.onReset(load),
    son('jobs', draw), son('promptJobs', draw), son('online', draw),
  ];
  return {
    unmount() {
      flushAll();
      dead = true;
      reload.cancel();
      live.delete(api);
      offs.forEach((off) => off && off());
      root.remove();
    },
  };
}
