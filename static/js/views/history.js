// 歷史: every finished job with filters, multi select, restore from a file; #/history/<id> shows one entry.
import { on as son } from '../core/store.js';
import { get, post, upload } from '../core/api.js';
import * as events from '../core/events.js';
import { h, clear, keyed, debounce } from '../core/dom.js';
import { t } from '../core/i18n.js';
import { toast, menu, busy } from '../core/ui.js';
import {
  ACTIVE, FINISHED, btn, chips, txt, show, badgeClass, stateText, wsName, jobWs, jobWsName, jobTitle, fileTitle, learn, onNames, sizeText, setPoster, hoverPlay, posterClicks, openViewer,
  emptyBox, errorBox, loadingBox, openHash, when, moreRow, dropZone, chooseFiles, isLocal, fail, routeArg, WS_LIST,
} from '../records/common.js';
import { run, jobMenu, removeJobs, setMeta, clearHistory, importWorkflow, rerun, getJob } from '../records/actions.js';
import { openCompare } from '../records/compare.js';
import { pickJob } from '../records/picker.js';
import { mountDetail } from '../records/detail.js';

const KEY = 'h3tela.histFilter';
const EMPTY = { ws: '', state: '', fav: false, rating: '', q: '' };

const FILMS = ['md', 'story', 'rfilm'];              // all three are md for the server
const RATES = ['4-5', '3', '1-2', 'none'];

function loadFilter() {
  try {
    const old = JSON.parse(localStorage.getItem(KEY) || '{}');
    const out = Object.fromEntries(Object.keys(EMPTY).map((k) => [k, old[k] ?? EMPTY[k]]));
    if (!RATES.includes(out.rating)) out.rating = '';
    return out;
  } catch { return { ...EMPTY }; }
}

export function mount(el) {
  const root = h('div', { class: 'rc rc-history' });
  const listBox = h('div', null);
  const detailBox = h('div', null);
  root.append(listBox, detailBox);
  el.append(root);

  let filter = loadFilter();
  let rows = [];
  let more = false;
  let loading = false;
  let error = null;
  let loaded = false;
  let turn = 0;
  let cursor = '';        // created of the last row the server gave
  let selecting = false;
  let dead = false;
  let detail = null;
  let scroll = 0;
  const ticks = new Map();

  // ---- head and tools
  const search = h('input', { type: 'search', class: 'inp rc-search', value: filter.q, placeholder: t('records.search_prompt'), 'aria-label': t('records.search_prompt') });
  const bSel = btn(t('records.select_mode'), { icon: 'check', onclick: () => { selecting = !selecting; if (!selecting) ticks.clear(); draw(); } });
  const bFile = btn(t('records.from_file'), { icon: 'upload', title: t('records.from_file_hint'), onclick: async () => files(await chooseFiles({ accept: '.mp4,.json,.png,.jpg,.webp' })) });
  const bClear = btn(t('records.clear.go'), { icon: 'trash', onclick: async () => { if (await clearHistory()) load(true); } });
  const status = h('span', { class: 'status', role: 'status' });
  const cWs = chips((v) => set({ ws: v }), t('records.filter_mode'));
  const cState = chips((v) => set({ state: v }), t('records.filter_state'));
  const cMark = chips((v) => {
    if (v === 'fav') set({ fav: !filter.fav });
    else set({ rating: filter.rating === v ? '' : v });
  }, t('records.filter_mark'));
  const bulk = h('div', { class: 'rc-bulk', role: 'toolbar', 'aria-label': t('records.select_mode') });
  const grid = h('div', { class: 'rc-grid' });
  const state = h('div', null);
  const sentinel = moreRow(() => load(false));
  const filters = h('div', { class: 'rc-fbar' },
    h('div', { class: 'rc-frow' }, h('span', { class: 'flabel' }, t('records.filter_mode')), cWs.el),
    h('div', { class: 'rc-frow' }, h('span', { class: 'flabel' }, t('records.filter_state')), cState.el),
    h('div', { class: 'rc-frow' }, h('span', { class: 'flabel' }, t('records.filter_mark')), cMark.el));
  const panel = h('div', { class: 'panel' }, h('div', { class: 'row rc-tools' }, search, bSel, bFile, bClear, status), filters, bulk, grid, state, sentinel.el);
  listBox.append(h('h1', { class: 'vh' }, t('records.history.title')), h('p', { class: 'vs' }, t('records.history.sub')), panel);
  dropZone(root, files);

  function set(change) {
    filter = { ...filter, ...change };
    localStorage.setItem(KEY, JSON.stringify(filter));
    draw();
    load(true);
  }
  search.addEventListener('input', debounce(() => set({ q: search.value.trim() }), 300));

  const wsAsked = () => (FILMS.includes(filter.ws) ? 'md' : filter.ws);
  function query(before) {
    const p = new URLSearchParams({ limit: '60' });
    if (filter.ws) p.set('ws', wsAsked());
    if (filter.state) p.set('state', filter.state);
    if (filter.fav) p.set('fav', '1');
    if (filter.rating) p.set('rating', filter.rating);
    if (filter.q) p.set('q', filter.q);
    if (before) p.set('before', before);
    return `/api/history?${p}`;
  }
  async function load(fresh) {
    if (loading && !fresh) return;
    turn += 1;
    const mine = turn;
    loading = true;
    error = null;
    if (fresh) { more = false; draw(); }
    try {
      const own = filter.ws;
      const got = [];
      let at = fresh ? '' : cursor;
      let res;
      do {
        res = await get(query(at));
        if (FILMS.includes(own)) await Promise.all(res.rows.map(learn));
        if (mine !== turn || dead) return;
        got.push(...res.rows.filter((r) => !own || jobWs(r) === own));
        if (res.rows.length) at = res.rows[res.rows.length - 1].created;
      } while (res.more && res.rows.length && got.length < 12);
      cursor = at;
      if (fresh) rows = got;
      else { const have = new Set(rows.map((r) => r.id)); rows = rows.concat(got.filter((r) => !have.has(r.id))); }
      more = !!res.more && res.rows.length > 0;
      loaded = true;
    } catch (e) {
      if (mine !== turn || dead) return;
      error = e;
    }
    loading = false;
    draw();
  }
  const refresh = debounce(() => load(true), 600);

  // ---- files: a finished film finds its entry, a JSON is a workflow
  async function files(list) {
    const f = list[0];
    if (!f) return;
    if (/\.json$/i.test(f.name)) { importWorkflow(f); return; }
    try {
      const res = await busy(bFile, upload(`/api/history/match?name=${encodeURIComponent(f.name)}&size=${f.size}`, f.slice(0, 1 << 20)));
      const ids = res.ids || [];
      if (!ids.length) { toast(t('records.match_none', { name: f.name }), { kind: 'warn', ms: 9000 }); return; }
      openHash('history', ids[0]);
      toast(ids.length > 1 ? t('records.match_many', { n: ids.length }) : t('records.match_one'), { kind: 'ok' });
    } catch (e) { fail(e); }
  }

  // ---- cards
  function make(row) {
    let cur = row;
    const e = {
      pic: h('div', { class: 'rc-poster', tabindex: '0', role: 'button' }), tag: h('span', { class: 'rc-tag' }), dot: h('i', { class: 'rc-dot' }), vers: h('span', { class: 'rc-vers' }),
      marks: h('span', { class: 'rc-marks' }), tick: h('input', { type: 'checkbox', class: 'rc-tick', 'aria-label': t('records.select') }),
      cap: h('a', { class: 'rc-cap' }), sub: h('div', { class: 'rc-cap2' }), err: h('div', { class: 'rc-err' }), foot: h('div', { class: 'rc-foot2' }),
    };
    const open = () => { if (selecting) flip(cur); else openHash('history', cur.id); };
    const play = (full) => { if (!selecting && cur.final) openViewer([{ file: cur.final, title: jobTitle(cur), sub: sizeText(cur).join(' · '), name: `${fileTitle(cur)}.mp4` }], 0, { fullscreen: full }); };
    e.play = btn(t('records.play'), { icon: 'play', only: true, kind: '', onclick: () => play(false) });
    e.play.classList.add('rc-play');
    e.pic.append(e.tag, e.dot, e.vers, e.marks, e.play);
    posterClicks(e.pic, { open, play });
    e.pic.addEventListener('keydown', (ev) => { if (ev.target === e.pic && (ev.key === 'Enter' || ev.key === ' ')) { ev.preventDefault(); open(); } });
    hoverPlay(e.pic, () => (selecting ? null : cur.final));
    e.tick.addEventListener('change', () => flip(cur, e.tick.checked));
    e.fav = btn(t('records.fav'), { icon: 'star', only: true, onclick: () => change(cur, { fav: !cur.fav }) });
    e.rate = btn(t('records.rate'), { onclick: () => menu(e.rate, [5, 4, 3, 2, 1, 0].map((n) => ({
      label: n ? t('records.rate_item', { n, word: t(`records.rate_${n}`) }) : t('records.rate_none'),
      icon: n && n === cur.rating ? 'check' : undefined, disabled: !n && !cur.rating, run: () => change(cur, { rating: n }) }))) });
    e.more = btn(t('records.menu'), { icon: 'more', only: true, onclick: () => menu(e.more, jobMenu(cur, { onCompare: compareWith })) });
    e.foot.append(e.fav, e.rate, h('span', { class: 'rc-gap' }), e.more);
    const card = h('article', { class: 'rc-card' }, e.pic, e.tick, e.cap, e.sub, e.err, e.foot);
    card.rc = e;
    card.set = (r) => { cur = r; };
    return card;
  }
  function fill(card, row) {
    const e = card.rc;
    card.set(row);
    setPoster(e.pic, row.thumb || row.final, {});
    e.pic.setAttribute('aria-label', jobTitle(row));
    txt(e.tag, jobWsName(row));
    e.dot.className = `rc-dot ${badgeClass(row)}`;
    e.dot.title = stateText(row);
    show(e.vers, row.versions > 1);
    txt(e.vers, t('records.versions', { n: row.versions }));
    show(e.play, !!row.final && !selecting);
    show(e.tick, selecting);
    e.tick.checked = ticks.has(row.id);
    card.classList.toggle('on', ticks.has(row.id));
    txt(e.cap, jobTitle(row));
    e.cap.href = `#/history/${row.id}`;
    e.cap.title = jobTitle(row);
    txt(e.sub, [when(row.created), ...sizeText(row).slice(0, 1), row.blocks > 1 ? t('records.n_blocks', { n: row.blocks }) : ''].filter(Boolean).join(' · '));
    const err = row.error ? row.error.title || row.error.code : row.state === 'canceled' ? t('records.state.canceled') : '';
    txt(e.err, err);
    e.err.classList.toggle('rc-saved', !row.error);
    show(e.err, !!err);
    press(e.fav, row.fav);
    txt(e.rate, row.rating ? t('records.rate_n', { n: row.rating }) : t('records.rate'));
    e.rate.classList.toggle('on', !!row.rating);
    show(e.rate, !!row.final || !!row.rating);
  }
  function press(b, on) { b.classList.toggle('on', !!on); b.setAttribute('aria-pressed', String(!!on)); }
  function flip(row, on = !ticks.has(row.id)) { if (on) ticks.set(row.id, row); else ticks.delete(row.id); draw(); }
  async function change(row, what) {
    const res = await setMeta(row.id, what);
    if (res) merge(res);
    if (res && what.rating) askWhy(row.id, what.rating);
  }
  /** A rating without a note teaches the AI nothing. */
  async function askWhy(id, n) {
    const job = await getJob(id).catch(() => null);
    if (job && !(job.note || '').trim()) toast(t('records.rate_why', { n }), { kind: 'ok', action: { label: t('records.rate_write'), run: () => openHash('history', id) } });
  }
  function merge(row) {
    const i = rows.findIndex((r) => r.id === row.id);
    if (i < 0) return false;
    rows[i] = { ...rows[i], ...row, versions: row.versions ?? rows[i].versions, group: row.group || rows[i].group };
    if (ticks.has(row.id)) ticks.set(row.id, rows[i]);
    draw();
    return true;
  }
  async function compareWith(row) {
    const id = await pickJob({ title: t('records.pick_other'), exclude: row.id });
    if (id) openCompare(row.id, id);
  }

  // ---- several at once
  async function again() {
    const list = [...ticks.values()].sort((a, b) => a.created - b.created);
    let n = 0;
    for (const r of list) { if (!(await rerun(r.id, 'new'))) break; n += 1; }
    if (n > 1) toast(t('records.sent_n', { n }), { kind: 'ok', action: { label: t('records.show_queue'), run: () => openHash('jobs') } });
  }
  function toList() {
    return run(async () => {
      const list = [...ticks.values()].slice(0, 50);
      const drafts = (await Promise.all(list.map((r) => getJob(r.id)))).map((j) => ({ ...j.draft, title: j.title || j.draft.title }));
      const res = await post('/api/items', { drafts });
      toast(t('records.batch.added_n', { n: res.items.length }), { kind: 'ok' });
      return res;
    });
  }
  function drawBulk() {
    show(bulk, selecting);
    if (!selecting) { clear(bulk); return; }
    const n = ticks.size;
    const list = [...ticks.values()];
    const had = bulk.contains(document.activeElement) ? document.activeElement.dataset.k : '';
    clear(bulk);
    const add = (k, label, icon, fn, off, why, danger) => {
      const b = btn(label, { icon, disabled: off, title: off ? why : '', kind: danger ? 'danger ghost mini' : 'ghost mini' });
      b.dataset.k = k;
      b.addEventListener('click', () => busy(b, Promise.resolve(fn())).then(draw));
      bulk.append(b);
      if (had === k) b.focus();
    };
    const none = t('records.tick_first');
    const whole = rows.length > 0 && rows.every((r) => ticks.has(r.id));
    bulk.append(h('b', null, t('records.selected', { n })));
    add('all', t(whole ? 'records.select_none' : 'records.select_all'), 'check', () => { for (const r of rows) if (whole) ticks.delete(r.id); else ticks.set(r.id, r); }, !rows.length, '');
    add('again', t('records.again'), 'refresh', again, !n, none);
    const plain = list.every((r) => ['multi', 'replace', 'fl', 't2v'].includes(r.ws));
    add('list', t('records.to_list'), 'addlist', toList, !n || !plain, n ? t('records.to_list_why') : none);
    add('cmp', t('records.compare'), 'compare', () => { openCompare(list[0].id, list[1].id); }, n !== 2 || list.some((r) => !r.final), t('records.two_needed'));
    add('del', t('records.delete'), 'trash', async () => { if (await removeJobs([...ticks.keys()])) { for (const id of ticks.keys()) drop(id); ticks.clear(); } }, !n, none, true);
    bulk.append(h('span', { class: 'rc-gap' }));
    add('end', t('records.select_end'), 'x', () => { selecting = false; ticks.clear(); }, false);
  }
  function drop(id) { rows = rows.filter((r) => r.id !== id); }

  function draw() {
    if (dead) return;
    cWs.set([{ id: '', label: t('records.all') }, ...WS_LIST.map((id) => ({ id, label: wsName(id) }))], filter.ws);
    cState.set([{ id: '', label: t('records.all') }, ...[...FINISHED].map((id) => ({ id, label: t(`records.state.${id}`) }))], filter.state);
    cMark.set([{ id: 'fav', label: t('records.fav'), tone: filter.fav ? 'on' : '' }, ...RATES.map((id) => ({ id, label: id === 'none' ? t('records.unrated') : t('records.rate_n', { n: id }), tone: filter.rating === id ? 'on' : '' }))], null);
    [filter.fav, ...RATES.map((id) => filter.rating === id)].forEach((on, i) => cMark.el.children[i].setAttribute('aria-pressed', String(on)));
    press(bSel, selecting);
    show(bClear, isLocal());
    const filtered = Object.keys(EMPTY).some((k) => filter[k] !== EMPTY[k]);
    txt(status, loaded ? t(more ? 'records.shown_more' : 'records.shown', { n: rows.length }) : '');
    keyed(grid, rows, (r) => r.id, make, fill);
    grid.classList.toggle('rc-dim', loading && loaded);
    drawBulk();
    clear(state);
    if (error) state.append(errorBox(error, () => load(!rows.length)));
    else if (!loaded) state.append(loadingBox());
    else if (!rows.length && !loading) {
      state.append(filtered
        ? emptyBox('search', t('records.none_filter'), '', btn(t('records.reset_filter'), { onclick: () => { search.value = ''; set({ ...EMPTY }); } }))
        : emptyBox('history', t('records.history.empty'), t('records.history.empty_hint'), btn(t('records.go_generate'), { kind: '', onclick: () => openHash('gen', 'multi') })));
    }
    show(sentinel.el, more && !error);
  }

  // ---- list or one entry
  function route() {
    const id = routeArg();
    if (id === (detail && detail.id)) return;
    if (detail) { detail.unmount(); detail = null; }
    show(listBox, !id);
    show(detailBox, !!id);
    if (id) {
      if (!scroll) scroll = window.scrollY;
      const row = rows.find((r) => r.id === id);
      detail = mountDetail(detailBox, { id, row, onChange: merge, onGone: () => { drop(id); draw(); openHash('history'); } });
      window.scrollTo(0, 0);
    } else {
      if (!loaded && !loading) load(true);
      const y = scroll;
      scroll = 0;
      requestAnimationFrame(() => window.scrollTo(0, y));
    }
  }

  const known = (row) => (!filter.ws || row.ws === wsAsked()) && (!filter.state || row.state === filter.state) && !filter.q && !filter.fav && !filter.rating;
  const offs = [
    events.on('job', (row) => { if (!merge(row) && !ACTIVE.has(row.state) && loaded && known(row)) refresh(); }),
    events.on('job_gone', (d) => { drop(d.id); ticks.delete(d.id); draw(); }),
    events.on('trash', () => { if (loaded) refresh(); }),
    events.onReset(() => load(true)),
    son('about', draw), onNames(draw),
  ];
  draw();
  route();
  return {
    update: route,
    unmount() {
      dead = true;
      refresh.cancel();
      sentinel.stop();
      offs.forEach((off) => off && off());
      if (detail) detail.unmount();
      root.remove();
    },
  };
}
