// 手動合併影片: order clips, choose the sound, start the join task, show running background tasks.
import { get as sget, on as son } from '../core/store.js';
import { post } from '../core/api.js';
import { h, clear, keyed, fmtDur } from '../core/dom.js';
import { t } from '../core/i18n.js';
import { sheet, toast } from '../core/ui.js';
import { btn, txt, show, setPoster, infoOf, infoText, baseName, openViewer, fail, clamp, errText } from './common.js';
import { useFile, run } from './actions.js';

/** files: [{file, name, info|null}] */
export function openJoin(files = []) {
  let clips = files.map((f, i) => ({ ...f, id: `${i}-${f.file.path}` }));
  let serial = clips.length;
  let sound = 'keep';
  const list = h('ol', { class: 'rc-clips' });
  const note = h('p', { class: 'hint', role: 'status' });
  const name = h('input', { type: 'text', class: 'inp', id: 'rc-join-name', maxlength: '80', placeholder: t('records.join.name_ph') });
  const seg = h('div', { class: 'seg', role: 'group' });
  seg.setAttribute('aria-label', t('records.join.sound'));
  const go = btn(t('records.join.go'), { icon: 'join', kind: '', onclick: start });
  const more = btn(t('records.join.add'), {
    icon: 'plus',
    onclick: async () => {
      const { pick } = await import('./picker.js');
      const got = await pick({ kinds: ['video'], multi: true, from: ['output', 'assets', 'history'] });
      add(got);
    },
  });
  const body = h('div', { class: 'rc' },
    h('p', { class: 'ph' }, t('records.join.help')), list, note,
    h('div', { class: 'rc-form' },
      h('div', { class: 'fld' }, h('span', { class: 'flabel', id: 'rc-join-l' }, t('records.join.name')), name),
      h('div', { class: 'fld' }, h('span', { class: 'flabel' }, t('records.join.sound')), seg)),
    h('div', { class: 'row rc-foot' }, more, h('span', { class: 'rc-gap' }), go));
  name.setAttribute('aria-labelledby', 'rc-join-l');
  const box = sheet({ title: t('records.join.title'), body, wide: true });

  function add(got) {
    for (const f of got) { serial += 1; clips.push({ ...f, id: `${serial}-${f.file.path}` }); }
    draw();
    load();
  }
  function move(id, d) {
    const i = clips.findIndex((c) => c.id === id);
    const j = i + d;
    if (i < 0 || j < 0 || j >= clips.length) return;
    [clips[i], clips[j]] = [clips[j], clips[i]];
    draw();
    const row = [...list.children].find((r) => r.dataset.id === id);
    const b = row && row.querySelector(d < 0 ? '.rc-up' : '.rc-down');
    if (b) (b.disabled ? row.querySelector(d < 0 ? '.rc-down' : '.rc-up') : b).focus();
  }
  function make(c) {
    const pic = h('span', { class: 'rc-clip-p' });
    const up = btn(t('records.up'), { icon: 'up', only: true, onclick: () => move(c.id, -1) });
    const down = btn(t('records.down'), { icon: 'down', only: true, onclick: () => move(c.id, 1) });
    up.classList.add('rc-up'); down.classList.add('rc-down');
    const li = h('li', { class: 'rc-clip' }, h('span', { class: 'rc-clip-n' }), pic,
      h('span', { class: 'rc-clip-m' }, h('b', null, c.name || baseName(c.file.path)), h('small', null)),
      up, down,
      btn(t('records.remove'), { icon: 'x', only: true, onclick: () => { clips = clips.filter((x) => x.id !== c.id); draw(); } }));
    li.dataset.id = c.id;
    li.draggable = true;
    li.addEventListener('dragstart', (e) => { e.dataTransfer.setData('text/x-rc-clip', c.id); e.dataTransfer.effectAllowed = 'move'; li.classList.add('rc-drag'); });
    li.addEventListener('dragend', () => li.classList.remove('rc-drag'));
    li.addEventListener('dragover', (e) => { if ([...e.dataTransfer.types].includes('text/x-rc-clip')) { e.preventDefault(); li.classList.add('rc-over'); } });
    li.addEventListener('dragleave', () => li.classList.remove('rc-over'));
    li.addEventListener('drop', (e) => {
      const from = e.dataTransfer.getData('text/x-rc-clip');
      li.classList.remove('rc-over');
      if (!from || from === c.id) return;
      e.preventDefault();
      const i = clips.findIndex((x) => x.id === from);
      const j = clips.findIndex((x) => x.id === c.id);
      if (i < 0 || j < 0) return;
      const [it] = clips.splice(i, 1);
      clips.splice(j, 0, it);
      draw();
    });
    return li;
  }
  function draw() {
    keyed(list, clips, (c) => c.id, make, (li, c) => {
      const i = clips.indexOf(c);
      txt(li.querySelector('.rc-clip-n'), i + 1);
      setPoster(li.querySelector('.rc-clip-p'), c.file, { kind: 'video', w: 160 });
      txt(li.querySelector('small'), c.error ? c.error : c.info ? infoText(c.info) : t('records.reading'));
      li.classList.toggle('bad', !!c.error);
      li.querySelector('.rc-up').disabled = i === 0;
      li.querySelector('.rc-down').disabled = i === clips.length - 1;
    });
    clear(seg);
    for (const [id, label] of [['keep', t('records.join.keep')], ['none', t('records.join.none')]]) {
      const b = h('button', { type: 'button', class: id === sound ? 'on' : '' }, label);
      b.setAttribute('aria-pressed', String(id === sound));
      b.addEventListener('click', () => { sound = id; draw(); seg.children[id === 'keep' ? 0 : 1].focus(); });
      seg.append(b);
    }
    const infos = clips.map((c) => c.info).filter(Boolean);
    const total = infos.reduce((s, x) => s + (x.duration || 0), 0);
    const words = clips.length ? [t('records.join.total', { n: clips.length, time: fmtDur(total) })] : [];
    if (new Set(infos.map((x) => `${x.w}x${x.h}`)).size > 1) words.push(t('records.join.mixed', { size: `${infos[0].w}×${infos[0].h}` }));
    if (sound === 'keep' && infos.some((x) => !x.has_audio) && infos.some((x) => x.has_audio)) words.push(t('records.join.silent'));
    const bad = clips.some((c) => c.error);
    if (clips.length < 2) words.push(t(clips.length ? 'records.join.need_two' : 'records.join.start'));
    else if (clips.length > 200) words.push(t('records.join.too_many'));
    else if (bad) words.push(t('records.join.bad_clip'));
    txt(note, words.join(' '));
    go.disabled = clips.length < 2 || clips.length > 200 || bad;
    go.title = go.disabled ? words[words.length - 1] : '';
  }
  async function load() {
    for (const c of clips) {
      if (c.info || c.error) continue;
      try { c.info = await infoOf(c.file); } catch (e) { c.error = errText(e); }
      if (!body.isConnected) return;
      draw();
    }
  }
  async function start() {
    go.disabled = true;
    try {
      await post('/api/media/join', { files: clips.map((c) => c.file), name: name.value.trim(), sound });
      box.close();
      toast(t('records.join_started'), { kind: 'ok' });
    } catch (e) {
      fail(e);
      draw();
    }
  }
  draw();
  load();
}

/** Panel 背景工作: joins, cuts and RefMod runs with progress. Hidden when there is nothing to show. */
export function mountTasks(el, { kinds = ['join', 'film', 'cuts', 'refmod'] } = {}) {
  const title = h('div', { class: 'rc-sec' }, t('records.tasks'));
  const list = h('div', { class: 'rc-tasks' });
  const root = h('section', { class: 'rc rc-taskbox' }, title, list);
  const seen = new Set();
  root.hidden = true;
  el.append(root);

  function make(task) {
    const bar = h('div', { class: 'bar' }, h('i'));
    const act = h('div', { class: 'row rc-acts' });
    const row = h('div', { class: 'rc-task' }, h('div', { class: 'rc-task-m' }, h('b', null), h('small', null), bar), act);
    row.dataset.id = task.id;
    return row;
  }
  function fill(row, task) {
    txt(row.querySelector('b'), task.title || t(`records.task.${task.kind}`));
    const running = task.state === 'running' || task.state === 'queued';
    txt(row.querySelector('small'), `${t(`records.task.${task.kind}`)} · ${task.error ? task.error.message : running && task.state === 'running'
      ? `${Math.round(clamp(task.done) * 100)}%` : t(`records.taskstate.${task.state}`)}`);
    row.classList.toggle('bad', task.state === 'error');
    show(row.querySelector('.bar'), running);
    row.querySelector('.bar i').style.width = `${clamp(task.done) * 100}%`;
    const act = row.querySelector('.rc-acts');
    const file = task.state === 'done' && task.result && task.result.file && task.result.file.src ? task.result.file : null;
    const sig = `${task.state}|${file ? file.path : ''}`;
    if (act.dataset.sig === sig) return;
    act.dataset.sig = sig;
    clear(act);
    if (running) act.append(btn(t('records.cancel'), { onclick: () => run(() => post(`/api/tasks/${task.id}/cancel`, {})) }));
    if (file) {
      act.append(
        btn(t('records.play'), { icon: 'play', onclick: () => openViewer([{ file, kind: 'video', title: task.title }]) }),
        btn(t('records.use'), { icon: 'plus', onclick: () => useFile(file) }),
      );
    }
    if (!running) act.append(btn(t('records.dismiss'), { icon: 'x', only: true, onclick: () => { seen.add(task.id); draw(); } }));
  }
  function draw() {
    const now = Date.now();
    const all = [...(sget('tasks') || new Map()).values()].filter((x) => kinds.includes(x.kind) && !seen.has(x.id)
      && (x.state === 'running' || x.state === 'queued' || (['join', 'film', 'refmod'].includes(x.kind) && now - x.created < 6 * 3600e3)));
    all.sort((a, b) => b.created - a.created);
    const rows = all.slice(0, 6);
    show(root, rows.length > 0);
    keyed(list, rows, (x) => x.id, make, fill);
  }
  draw();
  const off = son('tasks', draw);
  return { unmount() { off(); root.remove(); } };
}
