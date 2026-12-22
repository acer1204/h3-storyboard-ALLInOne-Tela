// 媒體庫: files in the ComfyUI output folder, uploaded material, trash.
import { get as sget, on as son } from '../core/store.js';
import { get, post } from '../core/api.js';
import * as events from '../core/events.js';
import { h, clear, keyed, debounce, fmtBytes } from '../core/dom.js';
import { t } from '../core/i18n.js';
import { s2t } from '../core/s2t.js';
import { toast, ask, menu, busy } from '../core/ui.js';
import {
  btn, chips, txt, show, setPoster, hoverPlay, openViewer, emptyBox, errorBox, loadingBox, openHash, when, moreRow, dropZone, chooseFiles, isLocal,
  downloadLink, infoText, stateText, wsName, jobWsName, jobTitle, learn, badgeClass, routeArg, baseName,
} from '../records/common.js';
import { inParts, run, useFile, undoTrash, restore } from '../records/actions.js';
import { acceptFor, uploadFiles, fromAsset } from '../records/picker.js';
import { openJoin, mountTasks } from '../records/join.js';

const TABS = ['output', 'assets', 'trash'];
const KINDS = ['image', 'video', 'audio'];
const BATCH = 240;

export function mount(el) {
  const root = h('div', { class: 'rc rc-library' });
  const tabs = h('div', { class: 'tabs', role: 'tablist' });
  const tasks = h('div', null);
  const place = h('div', null);
  root.append(h('h1', { class: 'vh' }, t('records.library.title')), h('p', { class: 'vs' }, t('records.library.sub')), tabs, tasks, place);
  el.append(root);
  const taskBox = mountTasks(tasks, { kinds: ['join', 'refmod'] });
  let tab = '';
  let page = null;

  for (const id of TABS) {
    const a = h('a', { class: 'tab', role: 'tab', href: `#/library/${id}`, 'data-id': id }, t(`records.tab.${id}`));
    tabs.append(a);
  }
  function route() {
    const want = TABS.includes(routeArg()) ? routeArg() : 'output';
    if (want === tab) return;
    tab = want;
    for (const a of tabs.children) { const on = a.dataset.id === tab; a.classList.toggle('on', on); a.setAttribute('aria-selected', String(on)); }
    if (page) page.unmount();
    clear(place);
    tasks.hidden = tab === 'trash';
    page = (tab === 'output' ? outputPage : tab === 'assets' ? assetPage : trashPage)(place);
  }
  route();
  return {
    update: route,
    unmount() { if (page) page.unmount(); taskBox.unmount(); root.remove(); },
  };
}

function press(b, on) { b.classList.toggle('on', !!on); b.setAttribute('aria-pressed', String(!!on)); }

/** Common card of the two file grids. `api` gives the actions of the tab. */
function fileCard(api) {
  return (item) => {
    let cur = item;
    const e = {
      pic: h('button', { type: 'button', class: 'rc-poster rc-wide' }), tag: h('span', { class: 'rc-tag' }), tick: h('input', { type: 'checkbox', class: 'rc-tick', 'aria-label': t('records.select') }),
      no: h('span', { class: 'rc-pickno' }), cap: h('div', { class: 'rc-cap' }), sub: h('div', { class: 'rc-cap2' }), foot: h('div', { class: 'rc-foot2' }),
    };
    e.play = h('span', { class: 'rc-playsign' });
    e.pic.append(e.tag, e.play);
    e.pic.addEventListener('click', () => (api.selecting() ? api.flip(cur) : api.view(cur)));
    hoverPlay(e.pic, () => (cur.kind === 'video' ? cur.file : null));
    e.tick.addEventListener('change', () => api.flip(cur));
    e.more = btn(t('records.menu'), { icon: 'more', only: true, onclick: () => menu(e.more, api.menu(cur)) });
    const link = downloadLink(cur.file, cur.name, { only: true });
    e.foot.append(btn(t('records.use'), { icon: 'plus', onclick: () => useFile(cur.file, { name: cur.name, info: cur.info || null }) }), h('span', { class: 'rc-gap' }), link, e.more);
    const card = h('article', { class: 'rc-card' }, e.pic, e.tick, e.no, e.cap, e.sub, e.foot);
    card.rc = e;
    card.set = (x) => { cur = x; };
    return card;
  };
}
function fillCard(card, x, ticks, selecting) {
  const e = card.rc;
  card.set(x);
  setPoster(e.pic, x.file, { kind: x.kind });
  e.pic.setAttribute('aria-label', x.name);
  e.pic.title = x.name;
  show(e.play, x.kind === 'video');
  txt(e.cap, x.name);
  e.cap.title = x.title || x.name;
  txt(e.sub, x.sub);
  txt(e.tag, x.tag || '');
  show(e.tag, !!x.tag);
  const at = [...ticks.keys()].indexOf(x.key);
  show(e.tick, selecting);
  e.tick.checked = at >= 0;
  show(e.no, at >= 0);
  txt(e.no, at + 1);
  card.classList.toggle('on', at >= 0);
}

/** Bar with the actions for ticked files; keeps the focus on the same button. */
function bulkBar(bar, on, build) {
  show(bar, on);
  const had = bar.contains(document.activeElement) ? document.activeElement.dataset.k : '';
  clear(bar);
  if (!on) return;
  build((k, label, icon, fn, off = false, why = '', danger = false) => {
    const b = btn(label, { icon, disabled: off, title: off ? why : '', kind: danger ? 'danger ghost mini' : 'ghost mini', onclick: fn });
    b.dataset.k = k;
    bar.append(b);
    if (had === k) b.focus();
  });
}

// ---------------------------------------------------------------- ComfyUI output

function outputPage(el) {
  let all = [];
  let loaded = false;
  let error = null;
  let truncated = false;
  let dead = false;
  let kind = '';
  let group = '';
  let q = '';
  let limit = BATCH;
  let selecting = false;
  const ticks = new Map();
  const search = h('input', { type: 'search', class: 'inp rc-search', placeholder: t('records.search_name'), 'aria-label': t('records.search_name') });
  const bNew = btn(t('records.refresh'), { icon: 'refresh', onclick: () => busy(bNew, load(true)) });
  const bSel = btn(t('records.select_mode'), { icon: 'check', onclick: () => { selecting = !selecting; if (!selecting) ticks.clear(); draw(); } });
  const bJoin = btn(t('records.join.open'), { icon: 'join', onclick: () => openJoin([...ticks.values()].filter((x) => x.kind === 'video').map((x) => ({ file: x.file, name: x.name, info: null }))) });
  const status = h('span', { class: 'status', role: 'status' });
  const cKind = chips((v) => { kind = v; limit = BATCH; draw(); }, t('records.filter_kind'));
  const cGroup = chips((v) => { group = v; limit = BATCH; draw(); }, t('records.filter_group'));
  const groupRow = h('div', { class: 'rc-frow' }, h('span', { class: 'flabel' }, t('records.filter_group')), cGroup.el);
  const bulk = h('div', { class: 'rc-bulk', role: 'toolbar', 'aria-label': t('records.select_mode') });
  const grid = h('div', { class: 'rc-grid' });
  const state = h('div', null);
  const more = moreRow(() => { if (limit < hits().length) { limit += BATCH; draw(); } });
  const panel = h('div', { class: 'panel' }, h('div', { class: 'row rc-tools' }, search, bNew, bSel, bJoin, status),
    h('div', { class: 'rc-fbar' }, h('div', { class: 'rc-frow' }, h('span', { class: 'flabel' }, t('records.filter_kind')), cKind.el), groupRow),
    bulk, state, grid, more.el);
  el.append(panel);

  async function load(fresh) {
    try {
      const res = await get(`/api/media${fresh ? '?fresh=1' : ''}`, { timeout: 60000 });
      if (dead) return;
      all = res.files.map((f) => ({
        key: f.path, path: f.path, name: f.name, title: f.path, kind: f.kind, size: f.size, group: f.group, job: f.job, file: { src: 'output', path: f.path },
        sub: `${fmtBytes(f.size)} · ${when(f.mtime)}`, tag: f.group ? t(`records.group.${f.group}`) : '',
      }));
      const have = new Set(all.map((x) => x.key));
      for (const k of [...ticks.keys()]) if (!have.has(k)) ticks.delete(k);
      truncated = !!res.truncated;
      loaded = true;
      error = null;
    } catch (e) { if (dead) return; error = e; }
    draw();
  }
  function base() { const s = q.toLowerCase(); return all.filter((x) => x.group === group && (!s || x.path.toLowerCase().includes(s))); }
  function hits() { return base().filter((x) => !kind || x.kind === kind); }

  const api = {
    selecting: () => selecting,
    flip(x) { if (ticks.has(x.key)) ticks.delete(x.key); else ticks.set(x.key, x); draw(); },
    view(x) {
      const list = hits().slice(0, limit);
      openViewer(list.map((y) => ({
        file: y.file, kind: y.kind, title: y.name, sub: y.sub,
        actions: [{ label: t('records.use'), icon: 'plus', run: () => useFile(y.file) }, y.job ? { label: t('records.open_job'), icon: 'history', run: () => openHash('history', y.job) } : null, { label: t('records.delete'), icon: 'trash', run: () => remove([y]) }],
      })), list.indexOf(x));
    },
    menu: (x) => [
      { id: 'use', label: t('records.use'), icon: 'plus', run: () => useFile(x.file) },
      { id: 'job', label: t('records.open_job'), icon: 'history', disabled: !x.job, why: t('records.no_job'), run: () => openHash('history', x.job) },
      { id: 'join', label: t('records.join.open'), icon: 'join', disabled: x.kind !== 'video', why: t('records.only_video'), run: () => openJoin([{ file: x.file, name: x.name, info: null }]) },
      null,
      { id: 'del', label: t('records.delete'), icon: 'trash', danger: true, run: () => remove([x]) },
    ],
  };
  async function remove(list) {
    const jobs = list.filter((x) => x.job).length;
    const r = await ask({
      title: t('records.media.del', { n: list.length }),
      body: h('div', null, h('p', null, t('records.media.del_body')), jobs ? h('p', { class: 'rc-warn' }, t('records.media.del_jobs', { n: jobs })) : null, list.length === 1 ? h('p', { class: 'rc-mono' }, list[0].path) : null),
      buttons: [{ id: 'no', label: t('records.cancel'), kind: 'ghost' }, { id: 'go', label: t('records.to_trash'), kind: 'danger' }],
    });
    if (!r || r.id !== 'go') return;
    const res = await run(() => inParts(list.map((x) => x.path), 500, (paths) => post('/api/media/delete', { paths })));
    if (!res) return;
    const gone = new Set(list.map((x) => x.key));
    all = all.filter((x) => !gone.has(x.key));
    gone.forEach((k) => ticks.delete(k));
    draw();
    undoTrash(t('records.media.del_done', { n: list.length }), res.trash);
  }

  const makeCard = fileCard(api);
  function draw() {
    if (dead) return;
    const inGroup = base();
    const list = hits();
    cKind.set([{ id: '', label: t('records.all'), n: inGroup.length }, ...KINDS.map((k) => ({ id: k, label: t(`records.kind.${k}`), n: inGroup.filter((x) => x.kind === k).length }))], kind);
    cGroup.set(['', 'film_blocks', 'compare'].map((g) => ({ id: g, label: t(`records.group.${g || 'main'}`), n: all.filter((x) => x.group === g).length })), group);
    show(groupRow, !!group || all.some((x) => x.group));
    press(bSel, selecting);
    const vids = [...ticks.values()].filter((x) => x.kind === 'video').length;
    bJoin.disabled = !loaded;
    bJoin.title = vids ? t('records.join.with', { n: vids }) : t('records.join.help');
    txt(status, loaded ? t('records.files_n', { n: list.length, size: fmtBytes(list.reduce((s, x) => s + x.size, 0)) }) + (truncated ? ` ${t('records.truncated')}` : '') : '');
    bulkBar(bulk, selecting, (add) => {
      const n = ticks.size;
      const none = t('records.tick_first');
      bulk.append(h('b', null, t('records.selected', { n })));
      add('all', t('records.select_shown'), 'check', () => { for (const x of list.slice(0, limit)) ticks.set(x.key, x); draw(); }, !list.length);
      add('join', t('records.join.open'), 'join', () => bJoin.click(), vids < 2, t('records.join.need_two'));
      add('del', t('records.delete'), 'trash', () => remove([...ticks.values()]), !n, none, true);
      bulk.append(h('span', { class: 'rc-gap' }));
      add('end', t('records.select_end'), 'x', () => { selecting = false; ticks.clear(); draw(); });
    });
    keyed(grid, list.slice(0, limit), (x) => x.key, makeCard, (c, x) => fillCard(c, x, ticks, selecting));
    clear(state);
    const status2 = sget('status');
    if (error) state.append(errorBox(error, () => load(true)));
    else if (!loaded) state.append(loadingBox());
    else if (status2 && status2.roots && !status2.roots.media) state.append(emptyBox('folder', t('records.no_root'), t('records.no_root_hint'), btn(t('records.open_settings'), { onclick: () => openHash('settings') })));
    else if (!all.length) state.append(emptyBox('media', t('records.media.empty'), t('records.media.empty_hint')));
    else if (!list.length) state.append(emptyBox('search', t('records.none_filter'), '', btn(t('records.reset_filter'), { onclick: () => { q = ''; search.value = ''; kind = ''; group = ''; draw(); } })));
    show(more.el, list.length > limit);
  }
  search.addEventListener('input', debounce(() => { q = search.value.trim(); limit = BATCH; draw(); }, 200));
  const again = debounce(() => load(false), 500);
  draw();
  load(false);
  const offs = [events.on('media', again), events.onReset(again), son('status', () => { if (loaded && !all.length) draw(); })];
  return { unmount() { dead = true; again.cancel(); more.stop(); offs.forEach((f) => f && f()); panel.remove(); } };
}

// ---------------------------------------------------------------- uploaded material

function assetPage(el) {
  let list = [];
  let hasMore = false;
  let loaded = false;
  let loading = false;
  let error = null;
  let dead = false;
  let kind = '';
  let q = '';
  let turn = 0;
  let selecting = false;
  let sending = null;
  const ticks = new Map();
  const search = h('input', { type: 'search', class: 'inp rc-search', placeholder: t('records.search_name'), 'aria-label': t('records.search_name') });
  const bUp = btn(t('records.upload'), { icon: 'upload', kind: 'mini', onclick: async () => send(await chooseFiles({ accept: acceptFor(KINDS), multiple: true })) });
  const bStop = btn(t('records.cancel'), { icon: 'stop', onclick: () => sending && sending.abort() });
  const bSel = btn(t('records.select_mode'), { icon: 'check', onclick: () => { selecting = !selecting; if (!selecting) ticks.clear(); draw(); } });
  const status = h('span', { class: 'status', role: 'status' });
  const cKind = chips((v) => { kind = v; load(true); }, t('records.filter_kind'));
  const bar = h('div', { class: 'bar' }, h('i'));
  const bulk = h('div', { class: 'rc-bulk', role: 'toolbar', 'aria-label': t('records.select_mode') });
  const grid = h('div', { class: 'rc-grid' });
  const state = h('div', null);
  const more = moreRow(() => load(false));
  const panel = h('div', { class: 'panel rc-dropbox' }, h('div', { class: 'row rc-tools' }, search, bUp, bStop, bSel, status), bar,
    h('div', { class: 'rc-fbar' }, h('div', { class: 'rc-frow' }, h('span', { class: 'flabel' }, t('records.filter_kind')), cKind.el), h('span', { class: 'hint' }, t('records.assets.drop'))), bulk, state, grid, more.el);
  bar.hidden = true;
  bStop.hidden = true;
  el.append(panel);
  dropZone(panel, send);

  async function send(files) {
    if (!files.length || sending) return;
    sending = new AbortController();
    show(bar, true); show(bStop, true);
    bUp.disabled = true;
    const done = await uploadFiles(files, (i, n, p, name) => {
      txt(status, t('records.uploading', { i: Math.min(i + 1, n), n, p: Math.round(p * 100), name }));
      bar.firstElementChild.style.width = `${((i + (i < n ? p : 0)) / n) * 100}%`;
    }, sending.signal);
    sending = null;
    if (dead) return;
    show(bar, false); show(bStop, false);
    bUp.disabled = false;
    if (done.length) toast(t('records.uploaded', { n: done.length }), { kind: 'ok' });
    load(true);
  }
  function view(a) {
    const x = fromAsset(a);
    return { ...x, uses: a.uses, stamp: a.used || a.created, title: (a.names || []).join('、'), tag: a.uses ? t('records.uses_n', { n: a.uses }) : '' };
  }
  async function load(fresh) {
    if (loading && !fresh) return;
    turn += 1;
    const mine = turn;
    loading = true;
    error = null;
    try {
      const p = new URLSearchParams({ limit: '120' });
      if (kind) p.set('kind', kind);
      if (q) p.set('q', q);
      if (!fresh && list.length) p.set('before', list[list.length - 1].stamp);
      const res = await get(`/api/assets?${p}`);
      if (mine !== turn || dead) return;
      const got = res.assets.map(view);
      const have = new Set(list.map((x) => x.key));
      const added = got.filter((x) => !have.has(x.key));
      list = fresh ? got : list.concat(added);
      hasMore = !!res.more && got.length > 0 && (fresh || added.length > 0);
      loaded = true;
    } catch (e) { if (mine !== turn || dead) return; error = e; }
    loading = false;
    draw();
  }
  const api = {
    selecting: () => selecting,
    flip(x) { if (ticks.has(x.key)) ticks.delete(x.key); else ticks.set(x.key, x); draw(); },
    view(x) {
      openViewer(list.map((y) => ({
        file: y.file, kind: y.kind, title: y.name, name: y.name, sub: infoText(y.info),
        actions: [{ label: t('records.use'), icon: 'plus', run: () => useFile(y.file, { name: y.name, info: y.info }) }, { label: t('records.delete'), icon: 'trash', run: () => remove([y]) }],
      })), list.indexOf(x));
    },
    menu: (x) => [
      { id: 'use', label: t('records.use'), icon: 'plus', run: () => useFile(x.file, { name: x.name, info: x.info }) },
      { id: 'uses', label: t('records.show_uses'), icon: 'history', run: () => remove([x], true) },
      { id: 'join', label: t('records.join.open'), icon: 'join', disabled: x.kind !== 'video', why: t('records.only_video'), run: () => openJoin([{ file: x.file, name: x.name, info: x.info }]) },
      null,
      { id: 'del', label: t('records.delete'), icon: 'trash', danger: true, run: () => remove([x]) },
    ],
  };
  /** Shows where the files are used, then offers both ways to delete them. */
  async function remove(files, only = false) {
    const uses = await run(() => Promise.all(files.map((x) => get(`/api/assets/${x.key}/uses`))));
    if (!uses) return;
    const jobs = new Map();
    let items = 0;
    const drafts = new Set();
    for (const u of uses) { for (const r of u.jobs || []) jobs.set(r.id, r); items += u.items || 0; (u.drafts || []).forEach((d) => drafts.add(d)); }
    const box = h('div', null);
    if (files.length === 1) box.append(h('p', { class: 'rc-mono' }, files[0].name));
    if (!jobs.size && !items && !drafts.size) box.append(h('p', null, t('records.assets.unused')));
    else {
      box.append(h('p', null, t('records.assets.used_by')));
      const ul = h('ul', { class: 'rc-uses' });
      await Promise.all([...jobs.values()].slice(0, 12).map(learn));
      for (const r of [...jobs.values()].slice(0, 12)) ul.append(h('li', null, h('span', { class: `badge ${badgeClass(r)}` }, stateText(r)), ' ', `${jobTitle(r)} · ${jobWsName(r)} · ${when(r.created)}`));
      if (jobs.size > 12) ul.append(h('li', null, t('records.and_more', { n: jobs.size - 12 })));
      if (items) ul.append(h('li', null, t('records.assets.in_items', { n: items })));
      if (drafts.size) ul.append(h('li', null, t('records.assets.in_drafts', { list: [...drafts].map(wsName).join('、') })));
      box.append(ul);
    }
    if (only) { await ask({ title: t('records.show_uses'), body: box, buttons: [{ id: 'ok', label: t('records.close'), kind: 'primary' }] }); return; }
    if (jobs.size) box.append(h('p', { class: 'hint' }, t('records.assets.keep_note')));
    const buttons = [{ id: 'no', label: t('records.cancel'), kind: 'ghost' }];
    if (jobs.size) buttons.push({ id: 'all', label: t('records.assets.with_history', { n: jobs.size }), kind: 'danger' });
    buttons.push({ id: 'file', label: t(jobs.size ? 'records.assets.only_library' : 'records.to_trash'), kind: jobs.size ? 'primary' : 'danger' });
    const r = await ask({ title: t('records.assets.del', { n: files.length }), body: box, buttons });
    if (!r || (r.id !== 'all' && r.id !== 'file')) return;
    const res = await run(() => inParts(files.map((x) => x.key), 500, (ids) => post('/api/assets/delete', { ids, with_history: r.id === 'all' }, { timeout: 60000 })));
    if (!res) return;
    drop(files.map((x) => x.key));
    undoTrash(t('records.media.del_done', { n: files.length }), res.trash);
  }
  function drop(ids) {
    const gone = new Set(ids);
    list = list.filter((x) => !gone.has(x.key));
    gone.forEach((k) => ticks.delete(k));
    draw();
  }
  const makeCard = fileCard(api);
  function draw() {
    if (dead) return;
    cKind.set([{ id: '', label: t('records.all') }, ...KINDS.map((k) => ({ id: k, label: t(`records.kind.${k}`) }))], kind);
    press(bSel, selecting);
    if (!sending) txt(status, loaded ? t(hasMore ? 'records.shown_more' : 'records.shown', { n: list.length }) : '');
    bulkBar(bulk, selecting, (add) => {
      const n = ticks.size;
      const vids = [...ticks.values()].filter((x) => x.kind === 'video');
      bulk.append(h('b', null, t('records.selected', { n })));
      add('all', t('records.select_shown'), 'check', () => { for (const x of list) ticks.set(x.key, x); draw(); }, !list.length);
      add('join', t('records.join.open'), 'join', () => openJoin(vids.map((x) => ({ file: x.file, name: x.name, info: x.info }))), vids.length < 2, t('records.join.need_two'));
      add('del', t('records.delete'), 'trash', () => remove([...ticks.values()]), !n, t('records.tick_first'), true);
      bulk.append(h('span', { class: 'rc-gap' }));
      add('end', t('records.select_end'), 'x', () => { selecting = false; ticks.clear(); draw(); });
    });
    keyed(grid, list, (x) => x.key, makeCard, (c, x) => {
      fillCard(c, x, ticks, selecting);
      txt(c.rc.sub, infoText(x.info));
    });
    clear(state);
    if (error) state.append(errorBox(error, () => load(!list.length)));
    else if (!loaded) state.append(loadingBox());
    else if (!list.length) {
      state.append(q || kind ? emptyBox('search', t('records.none_filter'), '', btn(t('records.reset_filter'), { onclick: () => { q = ''; kind = ''; search.value = ''; load(true); } }))
        : emptyBox('upload', t('records.assets.empty'), t('records.assets.empty_hint'), btn(t('records.upload'), { icon: 'upload', kind: '', onclick: () => bUp.click() })));
    }
    show(more.el, hasMore && !error);
  }
  search.addEventListener('input', debounce(() => { q = search.value.trim(); load(true); }, 250));
  const again = debounce(() => { if (!sending) load(true); }, 700);
  draw();
  load(true);
  const offs = [
    events.on('asset', (a) => {
      if (a.gone) { if (list.some((x) => x.key === a.id)) drop([a.id]); return; }
      const i = list.findIndex((x) => x.key === a.id);
      if (i >= 0) { list[i] = view({ uses: list[i].uses, ...a }); draw(); } else if (!q && (!kind || a.info.kind === kind) && loaded && !sending) again();
    }),
    events.onReset(again),
  ];
  return { unmount() { dead = true; if (sending) sending.abort(); again.cancel(); more.stop(); offs.forEach((f) => f && f()); panel.remove(); } };
}

// ---------------------------------------------------------------- trash

function trashPage(el) {
  let list = [];
  let loaded = false;
  let error = null;
  let dead = false;
  const bAll = btn(t('records.trash.empty_all'), { icon: 'trash', kind: 'danger mini', onclick: () => wipe({ all: true }, list.length) });
  const status = h('span', { class: 'status', role: 'status' });
  const rows = h('div', { class: 'rc-tasks' });
  const state = h('div', null);
  const panel = h('div', { class: 'panel' }, h('p', { class: 'ph' }, t('records.trash.sub')), h('div', { class: 'row rc-tools' }, bAll, status), state, rows);
  el.append(panel);

  async function load() {
    try {
      const res = await get('/api/trash');
      if (dead) return;
      list = res.entries.slice().sort((a, b) => b.ts - a.ts);
      loaded = true;
      error = null;
    } catch (e) { if (dead) return; error = e; }
    draw();
  }
  async function wipe(what, n) {
    const r = await ask({
      title: t('records.trash.wipe'), body: t('records.trash.wipe_body', { n }),
      buttons: [{ id: 'no', label: t('records.cancel'), kind: 'ghost' }, { id: 'go', label: t('records.trash.wipe'), kind: 'danger' }],
    });
    if (!r || r.id !== 'go') return;
    const res = await run(() => post('/api/trash/empty', { ...what, confirm: true }));
    if (res) { toast(t('records.trash.wiped', { size: fmtBytes(res.bytes || 0) }), { kind: 'ok' }); load(); }
  }
  function make(x) {
    const back = btn(t('records.restore'), { icon: 'restore', onclick: async () => { await busy(back, restore([x.id])); load(); } });
    const bin = btn(t('records.trash.wipe'), { icon: 'trash', only: true, onclick: () => wipe({ ids: [x.id] }, 1) });
    const row = h('div', { class: 'rc-task' }, h('div', { class: 'rc-task-m' }, h('b', null), h('small', null)), h('div', { class: 'row rc-acts' }, back, bin));
    row.bin = bin;
    return row;
  }
  function draw() {
    const local = isLocal();
    show(bAll, list.length > 0);
    bAll.disabled = !local;
    bAll.title = !local ? t('records.local_only') : '';
    txt(status, loaded ? t('records.trash.count', { n: list.length, size: fmtBytes(list.reduce((s, x) => s + (x.bytes || 0), 0)) }) : '');
    keyed(rows, list, (x) => x.id, make, (row, x) => {
      txt(row.querySelector('b'), s2t(x.title) || baseName(x.id));
      txt(row.querySelector('small'), [when(x.ts), t('records.trash.files', { n: x.files }), fmtBytes(x.bytes || 0)].join(' · '));
      row.bin.disabled = !local;
      row.bin.title = local ? t('records.trash.wipe') : t('records.local_only');
    });
    clear(state);
    if (error) state.append(errorBox(error, load));
    else if (!loaded) state.append(loadingBox());
    else if (!list.length) state.append(emptyBox('trash', t('records.trash.empty'), t('records.trash.empty_hint')));
  }
  draw();
  load();
  const offs = [events.on('trash', load), events.onReset(load), son('about', draw)];
  return { unmount() { dead = true; offs.forEach((f) => f && f()); panel.remove(); } };
}
