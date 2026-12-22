// Shared helpers of the records views: states, pictures, players, small dialogs.
import { get as sget, on as son } from '../core/store.js';
import { get, post, fileUrl, thumbUrl } from '../core/api.js';
import { h, clear, debounce, fmtBytes, fmtDate, fmtDur } from '../core/dom.js';
import { t, has } from '../core/i18n.js';
import { toast, ask } from '../core/ui.js';
import { s2t } from '../core/s2t.js';
import { icon as ic } from '../core/icons.js';

export const ACTIVE = new Set(['queued', 'preparing', 'submitting', 'running', 'joining']);
export const RUNNING = new Set(['preparing', 'submitting', 'running', 'joining']);
export const FINISHED = new Set(['done', 'reused', 'error', 'canceled']);
export const WS_LIST = ['multi', 'replace', 'fl', 't2v', 'md', 'pack', 'story', 'rfilm'];

const BADGE = {
  queued: 'b-mut', preparing: 'b-run', submitting: 'b-run', running: 'b-run', joining: 'b-run',
  done: 'b-ok', reused: 'b-ok', error: 'b-err', canceled: 'b-mut',
};

// ---- small DOM helpers -------------------------------------------------

export function txt(el, value) {
  const s = value == null ? '' : String(value);
  if (el.textContent !== s) el.textContent = s;
}

export function show(el, on) {
  if (el.hidden === !!on) el.hidden = !on;
}

/** Icon button or icon plus text button. */
export function btn(label, { icon = '', kind = 'ghost mini', title = '', onclick, disabled = false, only = false } = {}) {
  const el = h('button', { type: 'button', class: `btn ${kind}${only ? ' rc-ibtn' : ''}` });
  if (icon) el.append(ic(icon, 15));
  if (!only) el.append(h('span', null, label));
  if (title || only) el.title = title || label;
  if (only) el.setAttribute('aria-label', label);
  if (onclick) el.addEventListener('click', onclick);
  el.disabled = !!disabled;
  return el;
}

/** A link that downloads a file. */
export function downloadLink(ref, name = '', { only = false, cls = 'btn ghost mini' } = {}) {
  const el = h('a', { class: `${cls}${only ? ' rc-ibtn' : ''}`, href: fileUrl(ref, { dl: true, name: name || baseName(ref.path) }) });
  el.setAttribute('download', name || baseName(ref.path));
  el.append(ic('download', 15));
  if (only) {
    el.title = t('records.download');
    el.setAttribute('aria-label', t('records.download'));
  } else el.append(h('span', null, t('records.download')));
  return el;
}

/** 1 to 5, with the word of the choice beside it; the same button again takes the rating back. */
export function rateBar(value, onPick) {
  const word = h('span', { class: 'hint rc-rword' });
  const el = h('div', { class: 'rc-rate', role: 'group', 'aria-label': t('records.rate') });
  const keys = [1, 2, 3, 4, 5].map((n) => h('button', { type: 'button', class: 'fchip', title: t(`records.rate_${n}`), 'aria-label': t('records.rate_item', { n, word: t(`records.rate_${n}`) }),
    onclick: () => { const next = value() === n ? 0 : n; mark(next); onPick(next); } }, String(n)));
  const mark = (now) => {
    keys.forEach((b, i) => { b.classList.toggle('on', i + 1 === now); b.setAttribute('aria-pressed', String(i + 1 === now)); });
    txt(word, now ? t(`records.rate_${now}`) : t('records.rate_scale'));
  };
  el.append(...keys, word);
  mark(value());
  return el;
}

/** A row of filter pills; `value` is the active id. Returns {el, set(items, value)}. */
export function chips(onPick, label = '') {
  const el = h('div', { class: 'rc-chips', role: 'group' });
  if (label) el.setAttribute('aria-label', label);
  let sig = '';
  return {
    el,
    set(items, value) {
      const next = JSON.stringify([items, value]);
      if (next === sig) return;
      sig = next;
      const focused = el.contains(document.activeElement) ? document.activeElement.dataset.id : null;
      clear(el);
      for (const it of items) {
        const b = h('button', { type: 'button', class: `fchip${it.id === value ? ' on' : ''}${it.tone ? ` ${it.tone}` : ''}` });
        b.dataset.id = it.id;
        b.setAttribute('aria-pressed', String(it.id === value));
        b.append(it.label);
        if (it.n != null) b.append(h('span', { class: 'rc-n' }, String(it.n)));
        b.addEventListener('click', () => onPick(it.id));
        el.append(b);
        if (focused === it.id) b.focus();
      }
    },
  };
}

export function emptyBox(icon, title, hint = '', ...actions) {
  const el = h('div', { class: 'empty rc-empty' }, ic(icon, 30), h('b', null, title));
  if (hint) el.append(h('p', null, hint));
  if (actions.length) el.append(h('div', { class: 'row rc-center' }, ...actions));
  return el;
}

const waiting = new Map();
son('online', (on) => {
  for (const [el, retry] of [...waiting]) {
    if (el.isConnected && !on) continue;
    waiting.delete(el);
    if (el.isConnected) retry();
  }
});

export function errorBox(err, retry) {
  const el = h('div', { class: 'empty rc-empty rc-bad', role: 'alert' }, ic('warn', 30),
    h('b', null, t('records.load_failed')), h('p', null, errText(err)));
  if (retry) {
    el.append(btn(t('records.retry'), { icon: 'refresh', onclick: retry }));
    // the server is back: load again without a click
    waiting.set(el, retry);
  }
  return el;
}

export function loadingBox(text = '') {
  return h('div', { class: 'rc-loading', role: 'status' }, h('i', { class: 'rc-spin' }), h('span', null, text || t('records.loading')));
}

export function errText(err) {
  if (!err) return '';
  return err.message || err.code || String(err);
}

export function fail(err) {
  if (err && err.code === 'aborted') return;
  toast(errText(err), { kind: 'error', ms: 8000 });
}

export function baseName(path) {
  return String(path || '').split('/').pop();
}

export function sameRef(a, b) {
  return !!a && !!b && a.src === b.src && a.path === b.path;
}

export function kindOf(path) {
  const ext = String(path || '').split('.').pop().toLowerCase();
  if (['png', 'jpg', 'jpeg', 'webp', 'bmp', 'gif'].includes(ext)) return 'image';
  if (['wav', 'mp3', 'flac', 'm4a', 'ogg', 'aac'].includes(ext)) return 'audio';
  return 'video';
}

export function nat(a, b) {
  return String(a).localeCompare(String(b), 'zh-Hant', { numeric: true, sensitivity: 'base' });
}

export function isLocal() {
  const about = sget('about');
  return !!(about && about.local);
}

// ---- routes ------------------------------------------------------------

export function routeArg() {
  const part = location.hash.replace(/^#\/?/, '').split('?')[0].split('/')[1] || '';
  try { return decodeURIComponent(part); } catch { return part; }
}

export function openHash(...parts) {
  location.hash = `#/${parts.filter((p) => p !== '' && p != null).map(encodeURIComponent).join('/')}`;
}

export function openWs(ws) {
  if (ws === 'pack') openHash('packs');
  else if (['md', 'story', 'rfilm'].includes(ws)) openHash(ws);
  else openHash('gen', ws);
}

// ---- job wording -------------------------------------------------------

export function wsName(ws) {
  return has(`records.ws.${ws}`) ? t(`records.ws.${ws}`) : String(ws || '');
}

export function badgeClass(row) {
  if (row.cancel && ACTIVE.has(row.state)) return 'b-warn';
  if (row.wait && ACTIVE.has(row.state)) return 'b-warn';
  return BADGE[row.state] || 'b-mut';
}

export function stateText(row) {
  if (row.cancel && ACTIVE.has(row.state)) return t('records.state.canceling');
  if (row.wait && ACTIVE.has(row.state)) return t(`records.wait.${row.wait}`);
  return t(`records.state.${row.state}`);
}

export function setBadge(el, row) {
  const cls = `badge ${badgeClass(row)}`;
  if (el.className !== cls) el.className = cls;
  txt(el, stateText(row));
}

// ---- what an untitled job is called, and which page a storyboard came from.
// The rows of the server have neither the text nor the source, so a job is read once and the answer is kept.

const K_SAID = 'h3tela.said';
const NAME = 22;
const said = new Map((() => { try { return JSON.parse(localStorage.getItem(K_SAID) || '[]'); } catch { return []; } })());
const asked = new Map();
const line = [];
const hearers = new Set();
let reading = 0;
const tell = debounce(() => {
  try { localStorage.setItem(K_SAID, JSON.stringify([...said].slice(-400))); } catch { /* storage is full: only slower */ }
  for (const fn of [...hearers]) fn();
}, 60);

/** Calls fn when names became known; returns the way to stop. */
export function onNames(fn) {
  hearers.add(fn);
  return () => hearers.delete(fn);
}

/** First words of a wish or a prompt, without the field names and tags of a prompt. */
function brief(text, prompt) {
  let s = String(text || '');
  if (prompt) s = s2t(s.split(/^\s*(?:detailed_description|integrated_multimodal_description)\s*:/im)[1] || s).replace(/^\s*[a-z]+(?:_[a-z]+)+\s*:/gim, ' ').replace(/\[[^\]]*\]/g, ' ');
  s = s.replace(/<(picture|video|audio)\s+(\d+)>/gi, (_, k, n) => t(`records.card.${{ p: 'image', v: 'video', a: 'audio' }[k[0].toLowerCase()]}`, { n }))
    .replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ').trim();
  const all = [...s.replace(/[，。、,.;；\s]+$/, '')];
  return all.length > NAME ? `${all.slice(0, NAME).join('')}…` : all.join('');
}

/** Name of a draft without a title: 想拍什麼 when the prompt came from it, else the prompt. */
export function draftName(d) {
  const f = d.form || {};
  if (f.md && f.md.text) return String(f.md.name || '').replace(/\.(md|markdown|txt)$/i, '');
  const wish = brief(d.ai && d.ai.wish);
  const prompt = String(f.prompt || '').trim();
  if (wish && (!prompt || (d.stamp && d.stamp.job))) return wish;
  return brief(prompt, true) || wish;
}

/** story and rfilm write a storyboard, which is sent as md. */
function sourceOf(job) {
  if (job.ws !== 'md' || !(job.draft.stamp && job.draft.stamp.job)) return job.ws;
  return job.draft.form.mode === 'replace' ? 'rfilm' : 'story';
}

/** Resolves when name and source of the row are known, or cannot be read. */
export function learn(row) {
  if (!row || !row.id || row.draft || said.has(row.id) || (row.title && row.ws !== 'md')) return Promise.resolve();
  if (!asked.has(row.id)) asked.set(row.id, new Promise((done) => { line.push([row.id, done]); read(); }));
  return asked.get(row.id);
}

async function read() {
  if (reading >= 3 || !line.length) return;
  reading += 1;
  const [id, done] = line.shift();
  try {
    const job = await get(`/api/history/${encodeURIComponent(id)}`);
    said.set(id, { name: draftName(job.draft), ws: sourceOf(job) });
    asked.delete(id);
    tell();
  } catch (e) {
    if (e.status !== 404) setTimeout(() => asked.delete(id), 10000);        // asked again by a later draw
  }
  reading -= 1;
  done();
  read();
}

export function jobTitle(row) {
  if (row.title) return row.title;
  learn(row);
  const name = row.draft ? draftName(row.draft) : (said.get(row.id) || {}).name;
  return name || t('records.untitled', { ws: jobWsName(row) });
}

/** The title as a file name without its extension. */
export function fileTitle(row) {
  return jobTitle(row).replace(/[\\/:*?"<>|]+/g, ' ').replace(/…$/, '').trim() || row.ws;
}

/** The page a job was made on: md, story or rfilm for a storyboard, else its workspace. */
export function jobWs(row) {
  if (row.ws !== 'md') return row.ws;
  if (row.draft) return sourceOf(row);
  learn(row);
  return (said.get(row.id) || {}).ws || 'md';
}

export function jobWsName(row) {
  return wsName(jobWs(row));
}

export function sizeText(row) {
  const out = [];
  if (row.seconds) out.push(t('records.sec', { n: num(row.seconds, 2) }));
  if (row.size) out.push(row.size);
  return out;
}

export function num(v, digits = 2) {
  const n = Number(v);
  return Number.isFinite(n) ? String(+n.toFixed(digits)) : '';
}

/** Progress of the whole job, 0-1, or null when nothing is known yet. */
export function jobPart(row) {
  const p = row.progress;
  if (row.state === 'joining') return p && p.overall != null ? clamp(p.overall) : null;
  const own = p && p.overall != null ? clamp(p.overall) : null;
  if (row.blocks > 1) return clamp(((row.done_blocks || []).length + (own || 0)) / row.blocks);
  return own;
}

export function clamp(v) {
  return Math.min(1, Math.max(0, Number(v) || 0));
}

export function stageText(row) {
  const p = row.progress;
  if (!p) return '';
  if (has(`records.stage.${p.state}`)) return t(`records.stage.${p.state}`);
  return s2t(p.label || '');
}

export function previewText(row) {
  const pv = row.progress && row.progress.preview;
  if (!pv || row.state !== 'running') return '';
  if (pv.state === 'wait') return t('records.preview.wait');
  if (pv.state === 'unsupported') return t('records.preview.unsupported');
  if (pv.state !== 'live') return '';
  const step = pv.steps ? t('records.preview.step', { n: pv.step, total: pv.steps }) : t('records.preview.live');
  return pv.kind === 'linear' ? t('records.preview.rough', { step }) : step;
}

export function canResume(row) {
  return row.next != null && (row.state === 'error' || row.state === 'canceled');
}

export function canJoin(row) {
  if (row.kind === 'single' || ACTIVE.has(row.state)) return false;
  return (row.done_blocks || []).length > 1;
}

export function issueText(issue) {
  const key = `issue.${issue.code}`;
  const text = has(key) ? t(key, issue.details || {}) : s2t(issue.text || issue.code);
  return issue.block != null ? t('records.block_n', { n: issue.block }) + '：' + text : text;
}

export function issueList(issues) {
  const ul = h('ul', { class: 'rc-issues' });
  for (const it of issues || []) {
    ul.append(h('li', { class: it.level === 'block' ? 'e' : it.level === 'confirm' ? 'w' : 'i' }, issueText(it)));
  }
  return ul;
}

/** Findings of the prompt checks. */
export function findingList(findings) {
  const ul = h('ul', { class: 'rc-issues' });
  for (const f of findings || []) {
    const where = f.line ? t('records.line_n', { n: f.line }) : '';
    ul.append(h('li', { class: /^S/.test(f.code || '') ? 'w' : 'i' }, where + s2t(f.text || f.code || '')));
  }
  return ul;
}

/**
 * Runs call(confirm[]) and asks the user when the server wants a confirmation.
 * Resolves to null when the user steps back or the check refuses.
 */
export async function withConfirm(call, { title = '', codes = [] } = {}) {
  let confirm = [...codes];
  for (;;) {
    try {
      return await call(confirm);
    } catch (e) {
      const issues = (e.details && e.details.issues) || [];
      if (e.code === 'needs_confirm') {
        const fresh = issues.filter((i) => i.level === 'confirm' && !confirm.includes(i.code)).map((i) => i.code);
        if (!fresh.length) throw e;
        const r = await ask({
          title: title || t('records.confirm.title'),
          body: h('div', null, h('p', null, t('records.confirm.body')), issueList(issues.filter((i) => i.level === 'confirm'))),
          buttons: [{ id: 'no', label: t('records.cancel'), kind: 'ghost' }, { id: 'go', label: t('records.confirm.go'), kind: 'primary' }],
        });
        if (!r || r.id !== 'go') return null;
        confirm = [...new Set([...confirm, ...fresh])];
        continue;
      }
      if (e.code === 'preflight_failed' && issues.length) {
        await ask({
          title: t('records.refused.title'),
          body: h('div', null, h('p', null, t('records.refused.body')), issueList(issues.filter((i) => i.level === 'block'))),
          buttons: [{ id: 'ok', label: t('records.close'), kind: 'primary' }],
        });
        return null;
      }
      throw e;
    }
  }
}

// ---- posters, hover playback -------------------------------------------

/** Fills a box with a lazy thumbnail; does nothing when the file is the same. */
export function setPoster(box, ref, { kind = '', w = 320, gone = false } = {}) {
  const k = kind || (ref ? kindOf(ref.path) : 'none');
  const key = ref ? `${ref.src}/${ref.path}|${k}|${gone}` : `none|${k}`;
  if (box.dataset.poster === key) return;
  box.dataset.poster = key;
  dropHover(box);
  for (const old of box.querySelectorAll(':scope > .rc-pic, :scope > .rc-ph')) old.remove();
  const ph = h('span', { class: 'rc-ph' }, ic(k === 'audio' ? 'audio' : k === 'image' ? 'image' : 'film', 28));
  box.prepend(ph);
  if (gone) { ph.append(h('em', null, t('records.file_gone'))); return; }
  if (!ref || k === 'audio') return;
  const img = h('img', { class: 'rc-pic', alt: '', loading: 'lazy', decoding: 'async' });
  img.addEventListener('load', () => {
    if (img.naturalWidth <= 1) { img.remove(); ph.append(h('em', null, t('records.no_thumb'))); } else ph.remove();
  });
  img.addEventListener('error', () => { img.remove(); ph.append(h('em', null, t('records.no_thumb'))); });
  img.src = thumbUrl(ref, w);
  box.prepend(img);
}

let hover = null;

function endHover() {
  if (!hover) return;
  clearTimeout(hover.timer);
  if (hover.video) {
    hover.video.pause();
    hover.video.removeAttribute('src');
    hover.video.load();
    hover.video.remove();
  }
  hover = null;
}

function dropHover(box) {
  if (hover && hover.box === box) endHover();
}

/** Muted playback while the mouse rests on a poster. Only one plays at a time. */
export function hoverPlay(box, getRef) {
  box.addEventListener('pointerenter', (ev) => {
    if (ev.pointerType !== 'mouse') return;
    endHover();
    const ref = getRef();
    if (!ref || kindOf(ref.path) !== 'video') return;
    const mine = { box, video: null, timer: 0 };
    hover = mine;
    mine.timer = setTimeout(() => {
      if (hover !== mine || !box.isConnected) return;
      const v = h('video', { class: 'rc-hover', playsinline: true });
      v.muted = true; v.loop = true; v.autoplay = true;
      v.addEventListener('error', () => { if (hover === mine) endHover(); });
      v.src = fileUrl(ref);
      mine.video = v;
      box.append(v);
      v.play().catch(() => {});
    }, 160);
  });
  box.addEventListener('pointerleave', () => dropHover(box));
}

// ---- viewer ------------------------------------------------------------

/**
 * Full window viewer for pictures, videos and sound.
 * items: [{file, kind, title, sub, actions:[{label, icon, run}]}]
 */
export function openViewer(items, index = 0, { fullscreen = false } = {}) {
  endHover();
  const back = document.activeElement;
  const dlg = h('dialog', { class: 'rc-view' });
  dlg.setAttribute('aria-label', t('records.viewer'));
  const title = h('b', { class: 'rc-view-t' });
  const sub = h('span', { class: 'rc-view-s' });
  const acts = h('div', { class: 'rc-view-a' });
  const stage = h('div', { class: 'rc-view-b' });
  const prev = btn(t('records.prev'), { icon: 'left', only: true, onclick: () => step(-1) });
  const next = btn(t('records.next'), { icon: 'right', only: true, onclick: () => step(1) });
  prev.classList.add('rc-view-p'); next.classList.add('rc-view-n');
  dlg.append(h('div', { class: 'rc-view-h' }, h('div', { class: 'rc-view-m' }, title, sub), acts), stage, prev, next);
  let i = Math.max(0, Math.min(items.length - 1, index));
  let media = null;
  let closed = false;

  function stop() {
    if (media && media.tagName !== 'IMG') { media.pause(); media.removeAttribute('src'); media.load(); }
    media = null;
    clear(stage);
  }
  function close() {
    if (closed) return;
    closed = true;
    stop();
    document.removeEventListener('fullscreenchange', onFull);
    if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
    if (dlg.open) dlg.close();
    dlg.remove();
    if (back && back.isConnected) back.focus({ preventScroll: true });
  }
  function step(d) {
    const n = i + d;
    if (n < 0 || n >= items.length) return;
    i = n;
    draw();
  }
  function draw() {
    stop();
    const it = items[i];
    const kind = it.kind || kindOf(it.file.path);
    txt(title, it.title || baseName(it.file.path));
    txt(sub, [items.length > 1 ? `${i + 1} / ${items.length}` : '', it.sub || ''].filter(Boolean).join(' · '));
    clear(acts);
    for (const a of it.actions || []) {
      if (a) acts.append(btn(a.label, { icon: a.icon, onclick: () => { close(); a.run(); } }));
    }
    acts.append(downloadLink(it.file, it.name || ''), btn(t('records.close'), { icon: 'x', only: true, onclick: close }));
    const url = fileUrl(it.file);
    if (kind === 'image') {
      media = h('img', { alt: it.title || '' });
      media.src = url;
    } else {
      media = h(kind === 'audio' ? 'audio' : 'video', { controls: true, playsinline: true });
      media.autoplay = true;
      if (kind === 'video') media.loop = true;
      media.src = url;
    }
    media.addEventListener('error', () => {
      if (!media || !stage.isConnected) return;
      stop();
      stage.append(emptyBox('warn', t('records.play_failed'), t('records.play_failed_hint')));
    });
    stage.append(media);
    prev.disabled = i === 0;
    next.disabled = i === items.length - 1;
    show(prev, items.length > 1);
    show(next, items.length > 1);
    if (kind !== 'image') media.play().catch(() => {});
  }
  function onFull() {
    if (!document.fullscreenElement) close();
  }

  dlg.addEventListener('cancel', (e) => { e.preventDefault(); close(); });
  dlg.addEventListener('close', close);
  dlg.addEventListener('keydown', (e) => {
    e.stopPropagation();
    if (e.target.closest('video,audio')) return;
    if (e.key === 'ArrowLeft') step(-1);
    if (e.key === 'ArrowRight') step(1);
  });
  stage.addEventListener('click', (e) => { if (e.target === stage) close(); });
  document.body.append(dlg);
  dlg.showModal();
  draw();
  if (fullscreen && media && media.requestFullscreen) {
    media.requestFullscreen().then(() => document.addEventListener('fullscreenchange', onFull)).catch(() => {});
  }
  return { close };
}

/** Poster behaviour shared by queue and history cards: click opens, double click plays full screen. */
export function posterClicks(box, { open, play }) {
  let timer = 0;
  box.addEventListener('click', (e) => {
    if (e.target.closest('button,a,label,input') && e.target.closest('button,a,label,input') !== box) return;
    clearTimeout(timer);
    if (e.detail > 1) return;
    timer = setTimeout(open, e.detail === 0 ? 0 : 230);
  });
  box.addEventListener('dblclick', () => { clearTimeout(timer); play(true); });
}

// ---- file facts --------------------------------------------------------

export async function infoOf(ref) {
  return get(`/api/info/${ref.src}/${String(ref.path).split('/').map(encodeURIComponent).join('/')}`);
}

/** Turns any file into something a card may hold: {file, name, info}. */
export async function toCardFile(ref, name = '') {
  if (ref.src === 'asset' || ref.src === 'output') {
    return { file: { src: ref.src, path: ref.path }, name: name || baseName(ref.path), info: await infoOf(ref) };
  }
  const asset = await post('/api/assets/from', { file: ref, name: name || baseName(ref.path) });
  return { file: asset.file, name: name || (asset.names && asset.names[0]) || baseName(ref.path), info: asset.info };
}

export function infoText(info, bytes = true) {
  if (!info) return '';
  const out = [];
  if (info.w && info.h) out.push(`${info.w}×${info.h}`);
  if (info.duration) out.push(fmtDur(info.duration));
  if (info.fps) out.push(`${num(info.fps, 2)} fps`);
  if (info.kind === 'video') out.push(t(info.has_audio ? 'records.with_sound' : 'records.no_sound'));
  if (bytes && info.size) out.push(fmtBytes(info.size));
  return out.join(' · ');
}

export function when(ms) {
  return ms ? fmtDate(ms) : '';
}

/** Seconds a job took, or runs since. */
export function tookText(row) {
  if (!row.started || !row.ended) return '';
  return t('records.took', { time: fmtDur((row.ended - row.started) / 1000) });
}

/** Drop target for files from the computer. */
export function dropZone(el, onFiles) {
  let depth = 0;
  const isFiles = (e) => e.dataTransfer && [...e.dataTransfer.types].includes('Files');
  el.addEventListener('dragenter', (e) => { if (isFiles(e)) { e.preventDefault(); depth += 1; el.classList.add('rc-hot'); } });
  el.addEventListener('dragover', (e) => { if (isFiles(e)) { e.preventDefault(); e.dataTransfer.dropEffect = 'copy'; } });
  el.addEventListener('dragleave', (e) => { if (isFiles(e)) { depth = Math.max(0, depth - 1); if (!depth) el.classList.remove('rc-hot'); } });
  el.addEventListener('drop', (e) => {
    if (!isFiles(e)) return;
    e.preventDefault();
    depth = 0;
    el.classList.remove('rc-hot');
    const files = [...e.dataTransfer.files];
    if (files.length) onFiles(files);
  });
}

/** Opens the file chooser of the browser. */
export function chooseFiles({ accept = '', multiple = false } = {}) {
  return new Promise((resolve) => {
    const input = h('input', { type: 'file', class: 'sr-only' });
    input.accept = accept;
    input.multiple = multiple;
    input.addEventListener('change', () => { resolve([...input.files]); input.remove(); });
    input.addEventListener('cancel', () => { resolve([]); input.remove(); });
    document.body.append(input);
    input.click();
  });
}

/** Calls fn(more) when the sentinel comes near the screen; it can also be clicked. */
export function moreRow(fn) {
  const el = h('button', { type: 'button', class: 'rc-more' }, t('records.more'));
  el.addEventListener('click', fn);
  const io = 'IntersectionObserver' in window
    ? new IntersectionObserver((es) => { if (es.some((e) => e.isIntersecting) && !el.hidden) fn(); }, { rootMargin: '700px' })
    : null;
  if (io) io.observe(el);
  return { el, stop: () => io && io.disconnect() };
}
