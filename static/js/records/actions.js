// What can be done with a finished job: again, reuse, resume, join, delete, export.
import { get as sget, update as supdate } from '../core/store.js';
import { get, post, patch } from '../core/api.js';
import { h, clear } from '../core/dom.js';
import { t } from '../core/i18n.js';
import { toast, ask, sheet, copy } from '../core/ui.js';
import * as draft from '../core/draft.js';
import { icon as ic } from '../core/icons.js';
import {
  ACTIVE, btn, withConfirm, fail, openHash, openWs, wsName, canResume, canJoin, setPoster, kindOf,
  toCardFile, baseName, WS_LIST, fileTitle,
} from './common.js';

/** Runs an action and shows its error; null when it failed. */
export async function run(fn) {
  try {
    return await fn();
  } catch (e) {
    fail(e);
    return null;
  }
}

export function getJob(id) {
  return get(`/api/history/${encodeURIComponent(id)}`);
}

export function rerun(id, seed = 'new') {
  return run(async () => {
    const res = await withConfirm((confirm) => post(`/api/jobs/${id}/rerun`, { seed, confirm }));
    if (!res) return null;
    toast(t('records.sent'), { kind: 'ok', action: { label: t('records.show_queue'), run: () => openHash('jobs') } });
    warnings(res.warnings);
    return res;
  });
}

function warnings(list) {
  for (const w of list || []) toast(typeof w === 'string' ? w : w.text || '', { kind: 'warn', ms: 8000 });
}

export function resume(id) {
  return run(async () => {
    const res = await post(`/api/jobs/${id}/resume`, {});
    toast(t('records.resumed'), { kind: 'ok' });
    warnings(res.warnings);
    return res;
  });
}

export function joinJob(id) {
  return run(async () => {
    const res = await post(`/api/jobs/${id}/join`, { sound: 'keep' });
    toast(t('records.join_started'), { kind: 'ok' });
    return res;
  });
}

export function cancelJob(id) {
  return run(() => post(`/api/jobs/${id}/cancel`, {}));
}

export function setMeta(id, change) {
  return run(async () => {
    const row = await patch(`/api/history/${id}`, change);
    const jobs = sget('jobs');
    if (jobs && jobs.has(id)) supdate('jobs', (m) => { m.set(id, { ...m.get(id), ...row }); });
    return row;
  });
}

/** Puts the complete snapshot of a job back into its workspace, with a way back. */
export function reuse(row) {
  return run(async () => {
    const ws = row.ws;
    const before = draft.get(ws);
    const res = await draft.apply(ws, { job: row.id });
    openWs(ws);
    const missing = (res && res.missing) || [];
    if (missing.length) toast(t('records.reuse_missing', { list: missing.map(cardLabel).join('、') }), { kind: 'warn', ms: 9000 });
    toast(t('records.reused', { ws: wsName(ws) }), {
      kind: 'ok', ms: 9000,
      action: before ? { label: t('records.undo'), run: () => draft.replace(ws, before, 'undo') } : undefined,
    });
    return res;
  });
}

export function cardLabel(key) {
  const [kind, n] = String(key).split(':');
  return t(`records.card.${kind}`, { n });
}

/** Sends a long selection in parts the server accepts; resolves to {trash} of all parts. */
export async function inParts(list, size, call) {
  const trash = [];
  for (let i = 0; i < list.length; i += size) {
    const res = await call(list.slice(i, i + size));
    trash.push(...[].concat((res && res.trash) || []));
  }
  return { trash };
}

/** Deletes history entries after asking what shall happen to the files. */
export async function removeJobs(ids) {
  if (!ids.length) return false;
  const r = await ask({
    title: t('records.del.title', { n: ids.length }),
    body: t('records.del.body'),
    buttons: [
      { id: 'no', label: t('records.cancel'), kind: 'ghost' },
      { id: 'files', label: t('records.del.files'), kind: 'danger' },
      { id: 'rec', label: t('records.del.only'), kind: 'primary' },
    ],
  });
  if (!r || (r.id !== 'rec' && r.id !== 'files')) return false;
  const res = await run(() => inParts(ids, 500, (part) => post('/api/history/delete', { ids: part, files: r.id === 'files' })));
  if (!res) return false;
  undoTrash(t('records.del.done', { n: ids.length }), res.trash);
  return true;
}

/** Toast with 還原 for entries that just went to our trash. */
export function undoTrash(text, trash) {
  const ids = [].concat(trash || []).filter(Boolean);
  toast(text, {
    kind: 'ok', ms: 10000,
    action: ids.length ? { label: t('records.restore'), run: () => restore(ids) } : undefined,
  });
}

export function restore(ids) {
  return run(async () => {
    const res = await post('/api/trash/restore', { ids });
    if ((res.restored || []).length) toast(t('records.restored', { n: res.restored.length }), { kind: 'ok' });
    for (const f of res.failed || []) toast(f.message, { kind: 'error', ms: 8000 });
    return res;
  });
}

export async function clearHistory() {
  const word = '清空歷史';
  const r = await ask({
    title: t('records.clear.title'),
    body: t('records.clear.body', { word }),
    input: { value: '', placeholder: word, must: word },
    buttons: [{ id: 'no', label: t('records.cancel'), kind: 'ghost' }, { id: 'go', label: t('records.clear.go'), kind: 'danger' }],
  });
  if (!r || r.id !== 'go') return false;
  const res = await run(() => post('/api/history/clear', { confirm: word }));
  if (!res) return false;
  undoTrash(t('records.clear.done'), res.trash);
  return true;
}

/** Links and commands of one job as menu entries. */
export function jobMenu(row, { detail = true, onCompare } = {}) {
  const done = !ACTIVE.has(row.state);
  const file = row.final;
  const items = [];
  const add = (id, label, icon, runFn, disabled = false, why = '') => items.push({ id, label, icon, run: runFn, disabled, why, danger: id === 'del' });
  if (detail) add('open', t('records.open'), 'list', () => openHash('history', row.id));
  add('again', t('records.again'), 'refresh', () => rerun(row.id, 'new'));
  add('same', t('records.same'), 'refresh', () => rerun(row.id, 'same'));
  add('reuse', t('records.reuse'), 'restore', () => reuse(row));
  if (canResume(row)) add('resume', t('records.resume_at', { n: row.next }), 'play', () => resume(row.id));
  if (canJoin(row)) add('join', t('records.join_own'), 'join', () => joinJob(row.id));
  add('use', t('records.use'), 'plus', () => useFile(file, { name: `${fileTitle(row)}.mp4` }), !file, t('records.no_result'));
  add('last', t('records.use_last'), 'image', () => useFrame(file, 'last'), !file || kindOf(file.path) !== 'video', t('records.no_result'));
  if (onCompare) add('compare', t('records.compare'), 'compare', () => onCompare(row), !file, t('records.no_result'));
  add('flow', t('records.workflow'), 'download', () => exportWorkflow(row.id));
  if (done) add('del', t('records.delete'), 'trash', () => removeJobs([row.id]));
  return items;
}

export function exportWorkflow(id) {
  const a = h('a', { href: `/api/history/${encodeURIComponent(id)}/workflow` });
  a.setAttribute('download', '');
  document.body.append(a);
  a.click();
  a.remove();
}

/** Reads a ComfyUI workflow file into the workspace it belongs to. */
export async function importWorkflow(file) {
  await run(async () => {
    let workflow;
    try { workflow = JSON.parse(await file.text()); } catch { throw new Error(t('records.import.bad_json')); }
    const res = await post('/api/workflow/import', { workflow });
    const before = draft.get(res.ws);
    draft.replace(res.ws, res.draft, 'import');
    openWs(res.ws);
    warnings(res.warnings);
    toast(t('records.import.done', { ws: wsName(res.ws) }), {
      kind: 'ok', ms: 9000,
      action: before ? { label: t('records.undo'), run: () => draft.replace(res.ws, before, 'undo') } : undefined,
    });
  });
}

// ---- put a file into a card --------------------------------------------

const ROOM = { image: 9, video: 3, audio: 3 };

function slotsFor(ws, kind) {
  const d = draft.get(ws);
  if (!d || ws === 't2v') return [];
  const cards = d.cards || {};
  if (ws === 'fl') {
    if (kind !== 'image') return [];
    const first = d.form.first || 1;
    const last = d.form.last || (first === 2 ? 1 : 2);
    return [
      { key: `image:${first}`, label: t('records.first_frame'), card: cards[`image:${first}`], path: 'form.first', value: first },
      { key: `image:${last}`, label: t('records.last_frame'), card: d.form.last ? cards[`image:${last}`] : null, path: 'form.last', value: last },
    ];
  }
  const max = ws === 'rfilm' && kind === 'video' ? 1 : ROOM[kind];
  return Array.from({ length: max }, (_, i) => {
    const key = `${kind}:${i + 1}`;
    return { key, label: cardLabel(key), card: cards[key] };
  });
}

/** Dialog 當素材用: choose workspace and slot for a file. */
export async function useFile(ref, { name = '', info = null } = {}) {
  if (!ref) return;
  const kind = kindOf(ref.path);
  const spaces = WS_LIST.filter((ws) => slotsFor(ws, kind).length);
  if (!spaces.length) { toast(t('records.no_draft'), { kind: 'warn' }); return; }
  const remembered = localStorage.getItem('h3tela.useWs');
  let ws = spaces.includes(remembered) ? remembered : spaces[0];
  const tabs = h('div', { class: 'rc-chips', role: 'group' });
  const grid = h('div', { class: 'rc-slots' });
  const status = h('p', { class: 'hint' });
  const box = sheet({ title: t('records.use_title'), body: h('div', { class: 'rc' }, tabs, grid, status) });

  function draw() {
    clear(tabs);
    for (const id of spaces) {
      const b = h('button', { type: 'button', class: `fchip${id === ws ? ' on' : ''}` }, wsName(id));
      b.setAttribute('aria-pressed', String(id === ws));
      b.addEventListener('click', () => { ws = id; localStorage.setItem('h3tela.useWs', id); draw(); });
      tabs.append(b);
    }
    clear(grid);
    for (const slot of slotsFor(ws, kind)) {
      const pic = h('span', { class: 'rc-slot-p' });
      if (slot.card) setPoster(pic, slot.card.file, { kind, w: 160, gone: slot.card.gone });
      else pic.append(ic('plus', 22));
      const b = h('button', { type: 'button', class: `rc-slot${slot.card ? ' has' : ''}` }, pic,
        h('b', null, slot.label), h('small', null, slot.card ? t('records.will_replace', { name: slot.card.name }) : t('records.slot_free')));
      b.addEventListener('click', () => put(slot, b));
      grid.append(b);
    }
  }
  async function put(slot, b) {
    for (const x of grid.children) x.disabled = true;
    b.classList.add('busy');
    status.textContent = t('records.preparing_file');
    try {
      const card = info && (ref.src === 'asset' || ref.src === 'output') ? { file: ref, name: name || baseName(ref.path), info } : await toCardFile(ref, name);
      await draft.setCard(ws, slot.key, card, card.name);
      if (slot.path) draft.patch(ws, slot.path, slot.value, 'records');
      box.close();
      toast(t('records.put_done', { slot: slot.label, ws: wsName(ws) }), { kind: 'ok', action: { label: t('records.go_there'), run: () => openWs(ws) } });
    } catch (e) {
      fail(e);
      status.textContent = '';
      draw();
    }
  }
  draw();
}

/** Takes one frame of a video as a new picture and offers the slots. */
export function useFrame(ref, at) {
  return run(async () => {
    const asset = await post('/api/assets/frame', { file: ref, t: at });
    await useFile(asset.file, { name: (asset.names && asset.names[0]) || '', info: asset.info });
  });
}

/** Buttons 複製 for texts. */
export function copyButton(getText, label = '') {
  return btn(label || t('records.copy'), {
    icon: 'copy',
    onclick: async () => {
      const ok = await copy(getText());
      toast(t(ok ? 'records.copied' : 'records.copy_failed'), { kind: ok ? 'ok' : 'error' });
    },
  });
}
