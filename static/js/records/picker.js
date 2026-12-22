// Dialog to choose files from uploads, the ComfyUI output folder and earlier results.
import { get, upload } from '../core/api.js';
import { h, clear, debounce, fmtBytes } from '../core/dom.js';
import { t } from '../core/i18n.js';
import { sheet, toast } from '../core/ui.js';
import {
  btn, chips, txt, show, setPoster, hoverPlay, emptyBox, errorBox, loadingBox, moreRow, dropZone, chooseFiles, toCardFile, fail,
  infoText, when, jobWsName, jobTitle, fileTitle, onNames, sizeText, baseName, stateText, badgeClass,
} from './common.js';

const ACCEPT = {
  image: '.png,.jpg,.jpeg,.webp,.bmp',
  video: '.mp4,.mov,.mkv,.webm,.m4v,.avi',
  audio: '.wav,.mp3,.flac,.m4a,.ogg,.aac',
};

export function acceptFor(kinds) {
  return kinds.map((k) => ACCEPT[k]).filter(Boolean).join(',');
}

/** Uploads files one after the other; onStep(done, total, part, name). Returns the assets. */
export async function uploadFiles(files, onStep = () => {}, signal) {
  const out = [];
  for (let i = 0; i < files.length; i += 1) {
    const f = files[i];
    onStep(i, files.length, 0, f.name);
    try {
      out.push(await upload(`/api/assets?name=${encodeURIComponent(f.name)}`, f, {
        signal,
        onProgress: (p) => onStep(i, files.length, p, f.name),
      }));
    } catch (e) {
      if (e.code === 'aborted') break;
      toast(`${f.name}：${e.message}`, { kind: 'error', ms: 9000 });
    }
  }
  onStep(files.length, files.length, 1, '');
  return out;
}

// ---- sources: each returns pages of {key, file, name, kind, sub, info}

function assetSource(kinds) {
  let before = null;
  let q = '';
  return {
    reset(text) { before = null; q = text; },
    async page() {
      const out = [];
      let more = true;
      while (more && out.length < 24) {
        const p = new URLSearchParams({ limit: '60' });
        if (kinds.length === 1) p.set('kind', kinds[0]);
        if (q) p.set('q', q);
        if (before != null) p.set('before', before);
        const res = await get(`/api/assets?${p}`);
        more = !!res.more && res.assets.length > 0;
        if (res.assets.length) before = res.assets[res.assets.length - 1].used || res.assets[res.assets.length - 1].created;
        for (const a of res.assets) if (kinds.includes(a.info.kind)) out.push(fromAsset(a));
      }
      return { items: out, more };
    },
  };
}

export function fromAsset(a) {
  return { key: a.id, file: a.file, name: (a.names && a.names[0]) || baseName(a.file.path), kind: a.info.kind, sub: infoText(a.info, false), info: a.info };
}

function outputSource(kinds) {
  let all = null;
  let q = '';
  let at = 0;
  return {
    reset(text) { q = text.toLowerCase(); at = 0; },
    async page() {
      if (!all) all = (await get('/api/media')).files.filter((f) => kinds.includes(f.kind));
      const hits = all.filter((f) => (q ? f.path.toLowerCase().includes(q) : f.group !== 'compare'));
      const items = hits.slice(at, at + 120).map((f) => ({ key: f.path, file: { src: 'output', path: f.path }, name: f.name, kind: f.kind, sub: `${fmtBytes(f.size)} · ${when(f.mtime)}` }));
      at += 120;
      return { items, more: at < hits.length };
    },
  };
}

function historySource() {
  let before = null;
  let q = '';
  const seen = new Set();
  return {
    reset(text) { before = null; q = text; seen.clear(); },
    async page() {
      const p = new URLSearchParams({ limit: '60' });
      if (q) p.set('q', q);
      if (before != null) p.set('before', before);
      const res = await get(`/api/history?${p}`);
      if (res.rows.length) before = res.rows[res.rows.length - 1].created;
      const items = [];
      for (const r of res.rows) {
        if (seen.has(r.id)) continue;
        seen.add(r.id);
        if (r.final) items.push({ key: r.id, file: r.final, thumb: r.thumb, get name() { return `${fileTitle(r)}.mp4`; }, kind: 'video', sub: [when(r.created), ...sizeText(r), t('records.seed_n', { n: r.seed })].join(' · '), row: r });
      }
      return { items, more: !!res.more && res.rows.length > 0 };
    },
  };
}

/** The grid used by pick() and pickJob(). */
function board(source, { multi, chosen, onChange, onOpen }) {
  const grid = h('div', { class: 'rc-grid rc-pick' });
  const state = h('div', null);
  let busy = false;
  let turn = 0;
  const named = new Set();                                  // cells of jobs, whose names may come later
  const offNames = onNames(() => named.forEach((fn) => fn()));
  const more = moreRow(() => load(false));
  const el = h('div', null, grid, state, more.el);
  more.el.hidden = true;

  async function load(fresh, text = '') {
    if (fresh) { source.reset(text); turn += 1; clear(grid); named.clear(); clear(state); busy = false; more.el.hidden = true; }
    if (busy) return;
    busy = true;
    const mine = turn;
    if (fresh) state.append(loadingBox());
    try {
      const res = await source.page();
      if (mine !== turn) return;
      clear(state);
      for (const it of res.items) grid.append(cell(it));
      if (!grid.children.length && !res.more) state.append(emptyBox('film', t('records.pick.none'), t(text ? 'records.pick.none_q' : 'records.pick.none_hint')));
      more.el.hidden = !res.more;
    } catch (e) {
      if (mine !== turn) return;
      clear(state);
      state.append(errorBox(e, () => load(true, text)));
    } finally {
      if (mine === turn) busy = false;
    }
  }
  function cell(it) {
    const pic = h('span', { class: 'rc-poster' });
    setPoster(pic, it.thumb || it.file, { kind: it.thumb ? '' : it.kind });
    hoverPlay(pic, () => it.file);
    const cap = h('span', { class: 'rc-cap' });
    const tag = h('span', { class: 'rc-tag' });
    const b = h('button', { type: 'button', class: 'rc-card rc-pickc' }, pic, cap, h('span', { class: 'rc-cap2' }, it.sub));
    const name = () => {
      b.title = it.row ? jobTitle(it.row) : it.name;
      txt(cap, b.title);
      if (it.row) txt(tag, `${stateText(it.row)} · ${jobWsName(it.row)}`);
    };
    name();
    if (it.row) { named.add(name); pic.append(tag, h('i', { class: `rc-dot ${badgeClass(it.row)}` })); }
    const mark = () => { const on = chosen.has(it.key); b.classList.toggle('on', on); b.setAttribute('aria-pressed', String(on)); };
    b.addEventListener('click', () => {
      if (chosen.has(it.key)) chosen.delete(it.key);
      else {
        if (!multi) { chosen.clear(); grid.querySelectorAll('.on').forEach((x) => { x.classList.remove('on'); x.setAttribute('aria-pressed', 'false'); }); }
        chosen.set(it.key, it);
      }
      mark();
      onChange();
    });
    b.addEventListener('dblclick', () => { if (!multi) { chosen.clear(); chosen.set(it.key, it); onOpen(); } });
    mark();
    return b;
  }
  return { el, load, stop: () => { turn += 1; more.stop(); offNames(); } };
}

/**
 * pick({kinds, multi, from}) -> Promise<[{file, name, info}]>; [] when the user closes the dialog.
 * Files are always asset or output references.
 */
export function pick({ kinds = ['image', 'video', 'audio'], multi = false, from = ['assets', 'output', 'history'] } = {}) {
  return new Promise((resolve) => {
    const tabs = from.filter((id) => id !== 'history' || kinds.includes('video'));
    const chosen = new Map();
    let tab = tabs[0];
    let cur = null;
    let done = false;
    const abort = new AbortController();
    const search = h('input', { type: 'search', class: 'inp rc-search', placeholder: t('records.search_name') });
    search.setAttribute('aria-label', t('records.search_name'));
    const bar = chips((id) => { tab = id; open(); }, t('records.pick.source'));
    const up = btn(t('records.upload'), { icon: 'upload', onclick: async () => send(await chooseFiles({ accept: acceptFor(kinds), multiple: multi })) });
    const place = h('div', { class: 'rc-pickbox' });
    const info = h('span', { class: 'status', role: 'status' });
    const ok = btn(t('records.pick.ok'), { kind: '', onclick: finish });
    const body = h('div', { class: 'rc' }, h('div', { class: 'row rc-tools' }, bar.el, search, up), place,
      h('div', { class: 'row rc-foot' }, info, h('span', { class: 'rc-gap' }), ok));
    const box = sheet({
      title: t(kinds.length === 1 ? `records.pick.title_${kinds[0]}` : 'records.pick.title'), body, wide: true,
      onClose: () => { abort.abort(); if (cur) cur.stop(); if (!done) { done = true; resolve([]); } },
    });
    dropZone(body, send);

    function change() {
      txt(info, chosen.size ? t('records.selected', { n: chosen.size }) : t(multi ? 'records.pick.hint_multi' : 'records.pick.hint'));
      ok.disabled = !chosen.size;
    }
    function open() {
      bar.set(tabs.map((id) => ({ id, label: t(`records.src.${id}`) })), tab);
      show(up, tabs.includes('assets'));
      if (cur) cur.stop();
      chosen.clear();
      change();
      const source = tab === 'assets' ? assetSource(kinds) : tab === 'output' ? outputSource(kinds) : historySource();
      cur = board(source, { multi, chosen, onChange: change, onOpen: finish });
      clear(place).append(cur.el);
      cur.load(true, search.value.trim());
    }
    async function send(files) {
      if (!files.length) return;
      up.disabled = true;
      const assets = await uploadFiles(multi ? files : files.slice(0, 1), (i, n, p, name) => txt(info, t('records.uploading', { i: Math.min(i + 1, n), n, p: Math.round(p * 100), name })), abort.signal);
      if (done) return;
      up.disabled = false;
      const good = assets.filter((a) => kinds.includes(a.info.kind));
      if (good.length < assets.length) toast(t('records.pick.wrong_kind'), { kind: 'warn' });
      if (!good.length) { change(); return; }
      if (!multi || tab !== 'assets') { end(good.map(plain)); return; }
      const keep = new Map(chosen);
      open();
      for (const [k, v] of keep) chosen.set(k, v);
      for (const a of good) chosen.set(a.id, fromAsset(a));
      change();
    }
    async function finish() {
      if (!chosen.size) return;
      ok.disabled = true;
      ok.classList.add('busy');
      txt(info, t('records.preparing_file'));
      try {
        const out = [];
        for (const it of chosen.values()) out.push(it.info ? { file: it.file, name: it.name, info: it.info } : await toCardFile(it.file, it.name));
        if (!done) end(out);
      } catch (e) {
        fail(e);
        ok.classList.remove('busy');
        change();
      }
    }
    function end(list) {
      done = true;
      resolve(list);
      box.close();
    }
    const plain = (a) => { const x = fromAsset(a); return { file: x.file, name: x.name, info: x.info }; };
    search.addEventListener('input', debounce(() => cur && cur.load(true, search.value.trim()), 250));
    open();
  });
}

/** Chooses one history entry with a video; resolves to its id or ''. */
export function pickJob({ title = '', exclude = '' } = {}) {
  return new Promise((resolve) => {
    const chosen = new Map();
    let done = false;
    const src = historySource();
    const inner = src.page.bind(src);
    src.page = async () => { const r = await inner(); return { ...r, items: r.items.filter((x) => x.key !== exclude) }; };
    const search = h('input', { type: 'search', class: 'inp rc-search', placeholder: t('records.search_prompt') });
    search.setAttribute('aria-label', t('records.search_prompt'));
    const ok = btn(t('records.pick.ok_compare'), { kind: '', onclick: () => end([...chosen.keys()][0] || '') });
    ok.disabled = true;
    const list = board(src, { multi: false, chosen, onChange: () => { ok.disabled = !chosen.size; }, onOpen: () => end([...chosen.keys()][0]) });
    const box = sheet({
      title: title || t('records.pick_other'), wide: true,
      body: h('div', { class: 'rc' }, h('div', { class: 'row rc-tools' }, search), h('div', { class: 'rc-pickbox' }, list.el), h('div', { class: 'row rc-foot' }, h('span', { class: 'rc-gap' }), ok)),
      onClose: () => { list.stop(); if (!done) { done = true; resolve(''); } },
    });
    function end(id) { done = true; resolve(id); box.close(); }
    search.addEventListener('input', debounce(() => list.load(true, search.value.trim()), 250));
    list.load(true, '');
  });
}
