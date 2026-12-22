// One history entry: player, versions, rating, settings, prompt, runs and the data sent to ComfyUI.
import { get, post } from '../core/api.js';
import * as events from '../core/events.js';
import { h, clear, debounce, fmtDur, fmtBytes } from '../core/dom.js';
import { t, has } from '../core/i18n.js';
import { s2t } from '../core/s2t.js';
import { toast, menu, busy } from '../core/ui.js';
import {
  ACTIVE, btn, chips, txt, show, setBadge, stateText, badgeClass, jobWsName, jobTitle, fileTitle, setPoster, openViewer, emptyBox, errorBox, loadingBox,
  openHash, when, num, tookText, downloadLink, canResume, canJoin, issueList, jobPart, stageText, clamp, rateBar,
} from './common.js';
import {
  run, getJob, rerun, reuse, resume, joinJob, cancelJob, setMeta, removeJobs, useFile, useFrame, copyButton, exportWorkflow, cardLabel, jobMenu,
} from './actions.js';
import { loadPlayer, plainPlayer, openCompare } from './compare.js';
import { pickJob } from './picker.js';
import { presetName } from '../gen/util.js';

export function mountDetail(el, { id, row = null, onChange = () => {}, onGone = () => {} }) {
  let job = null;
  let dead = false;
  let player = null;
  let playerKey = '';
  let pickKey = '';       // chosen result: "film" or the uid
  let mode = 'pair';      // pair | white | compare
  let versions = [];
  let group = row && row.group;
  let unsent = null;      // a note the server does not have yet
  let sendNote = () => {};
  let xp = null;          // 模型經驗, to show what became of the rating
  let tellLearnt = () => {};
  let since = null;       // xp.updated when the rating was last changed here: until it moves, the AI has not read it
  const saved = h('small', { class: 'rc-saved', role: 'status' });

  const root = h('div', { class: 'rc-detail' });
  const back = btn(t('records.back'), { icon: 'left', onclick: () => openHash('history') });
  const title = h('input', { type: 'text', class: 'inp rc-title-in', maxlength: 120, 'aria-label': t('records.rename'), title: t('records.rename') });
  const badge = h('span', { class: 'badge' });
  const more = btn(t('records.menu'), { icon: 'more', only: true });
  const line = h('p', { class: 'rc-sub rc-factline' });
  const vers = h('div', { class: 'rc-chips rc-verbar', role: 'group', 'aria-label': t('records.versions_all') });
  const notice = h('div', null);
  const state = h('div', null);
  const picks = chips((v) => { pickKey = v; mode = 'pair'; drawMedia(); }, t('records.results'));
  const modes = chips((v) => { mode = v; drawMedia(); }, t('records.view'));
  const stage = h('div', { class: 'rc-stagebox' });
  const facts = h('p', { class: 'rc-sub' });
  const acts = h('div', { class: 'row rc-acts' });
  const review = h('div', { class: 'rc-review' });
  const params = h('div', { class: 'rc-ctx' });
  const cards = h('div', { class: 'rc-cards' });
  const text = h('div', null);
  const blocks = h('div', null);
  const techBox = h('div', null);
  const tech = h('details', { class: 'panel rc-det rc-dwide' }, h('summary', null, t('records.tech')), techBox);
  const main = h('div', { class: 'rc-dmain' },
    h('div', { class: 'panel rc-dleft' }, picks.el, modes.el, stage, facts, acts),
    h('div', { class: 'rc-dright' }, h('div', { class: 'panel' }, review), h('div', { class: 'panel' }, h('h3', null, t('records.params')), params, cards)),
    h('div', { class: 'panel rc-dwide' }, text), blocks, tech);
  root.append(h('div', { class: 'rc-dhead' }, back, title, badge, more), line, vers, notice, state, main);
  el.append(root);
  main.hidden = true;
  const head = (on) => { show(title, on); show(badge, on); show(more, on); };
  head(!!row);
  if (row) { title.value = jobTitle(row); setBadge(badge, row); }
  state.append(loadingBox());

  title.addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.isComposing) title.blur(); if (e.key === 'Escape' && job) { title.value = jobTitle(job); title.blur(); } });
  title.addEventListener('change', () => { if (job && title.value.trim() !== jobTitle(job)) meta({ title: title.value.trim() }); });
  more.addEventListener('click', () => {
    if (!job) return;
    const items = jobMenu(asRow(job), { detail: false, onCompare: compareWith }).filter((m) => m.id !== 'del');
    items.push({ id: 'del', label: t('records.delete'), icon: 'trash', danger: true, disabled: ACTIVE.has(job.state), why: t('records.still_active'), run: async () => { if (await removeJobs([id])) onGone(id); } });
    menu(more, items);
  });

  async function meta(change) {
    const res = await setMeta(id, change);
    if (!res) return false;
    job = { ...job, fav: res.fav, rating: res.rating, title: res.title, ...(change.tags ? { tags: change.tags } : {}), ...(change.note != null ? { note: change.note } : {}) };
    onChange(res);
    return true;
  }
  async function compareWith() {
    const other = await pickJob({ title: t('records.pick_other'), exclude: id });
    if (other) openCompare(id, other);
  }

  async function load() {
    try {
      const got = await getJob(id);
      if (dead) return;
      job = got;
      if (!group && got.group) group = got.group;
      clear(state);
      main.hidden = false;
      head(true);
      draw();
      loadVersions();
    } catch (e) {
      if (dead) return;
      clear(state);
      main.hidden = true;
      head(false);
      state.append(e.status === 404
        ? emptyBox('history', t('records.gone_title'), t('records.gone_hint'), btn(t('records.back'), { onclick: () => openHash('history') }))
        : errorBox(e, () => { clear(state).append(loadingBox()); load(); }));
    }
  }
  const reload = debounce(load, 300);

  async function loadVersions() {
    if (!group) { drawVersions(); return; }
    try {
      const res = await get(`/api/history?group=${encodeURIComponent(group)}&limit=60`);
      if (dead) return;
      versions = res.rows.slice().sort((a, b) => a.created - b.created);
    } catch { versions = []; }
    drawVersions();
  }
  function drawVersions() {
    clear(vers);
    show(vers, versions.length > 1);
    if (versions.length < 2) return;
    vers.append(h('span', { class: 'flabel' }, t('records.versions', { n: versions.length })));
    versions.forEach((v, i) => {
      const a = h('a', { class: `fchip${v.id === id ? ' on' : ''}`, href: `#/history/${v.id}`, title: `${when(v.created)} · ${stateText(v)}` }, h('i', { class: `rc-dot2 ${badgeClass(v)}` }), t('records.version_n', { n: i + 1 }), h('span', { class: 'rc-n' }, String(v.seed ?? '')));
      if (v.id === id) a.setAttribute('aria-current', 'true');
      vers.append(a);
    });
    const other = versions[versions.findIndex((v) => v.id === id) - 1] || versions.find((v) => v.id !== id);
    if (other && other.final && job && job.final) vers.append(btn(t('records.compare_prev'), { icon: 'compare', onclick: () => openCompare(other.id, id) }));
  }

  // ---- sections
  function newest() {
    const by = new Map();
    for (const r of job.results || []) by.set(String(r.block ?? ''), r);
    return [...by.values()];
  }
  function draw() {
    if (document.activeElement !== title) title.value = jobTitle(job);
    setBadge(badge, job);
    const one = (job.results || []).length === 1;            // the line under the video says the rest
    txt(line, [jobWsName(job), when(job.created), one ? '' : tookText(job), !one && job.seed != null ? t('records.seed_n', { n: job.seed }) : '', job.loaded_model ? t('records.loaded_model') : ''].filter(Boolean).join(' · '));
    drawNotice();
    drawMedia();
    drawReview();
    drawParams();
    drawText();
    drawBlocks();
    drawTech();
  }

  function drawNotice() {
    const sig = JSON.stringify([job.state, job.cancel, job.error, job.film && job.film.state, job.film && job.film.error, job.next, ACTIVE.has(job.state) && job.progress && [job.progress.state, Math.round((job.progress.overall || 0) * 100)]]);
    if (notice.dataset.sig === sig) return;
    notice.dataset.sig = sig;
    clear(notice);
    if (ACTIVE.has(job.state)) {
      const r = asRow(job);
      const part = jobPart(r);
      notice.append(h('div', { class: 'rc-note' }, h('div', { class: 'rc-line' }, h('span', null, [stateText(job), stageText(r)].filter(Boolean).join(' · ')), h('span', { class: 'rc-gap' }),
        btn(t('records.show_queue'), { icon: 'queue', onclick: () => openHash('jobs') }), btn(t('records.cancel'), { icon: 'stop', disabled: job.cancel, onclick: () => cancelJob(id) })),
      h('div', { class: `bar${part == null ? ' wait' : ''}` }, h('i', { style: part == null ? {} : { width: `${clamp(part) * 100}%` } }))));
    }
    if (job.error) {
      const e = job.error;
      const box = h('div', { class: 'rc-note rc-bad', role: 'alert' }, h('b', null, e.block != null ? `${t('records.block_n', { n: e.block })}：` : '', s2t(e.title || e.code)), e.advice ? h('p', null, s2t(e.advice)) : null);
      if (e.raw) box.append(h('details', null, h('summary', null, t('records.raw')), h('pre', null, e.raw)));
      const row2 = h('div', { class: 'row' });
      if (canResume(job)) row2.append(btn(t('records.resume_at', { n: job.next }), { icon: 'play', kind: 'mini', onclick: () => resume(id) }));
      row2.append(btn(t(canResume(job) ? 'records.from_start' : 'records.try_again'), { icon: 'refresh', kind: canResume(job) ? 'ghost mini' : 'mini', onclick: () => rerun(id, 'same') }), btn(t('records.reuse'), { icon: 'restore', onclick: () => reuse(asRow(job)) }));
      box.append(row2);
      notice.append(box);
    } else if (canResume(job)) {
      notice.append(h('div', { class: 'rc-note' }, h('div', { class: 'rc-line' }, t('records.stopped_at', { n: job.next }), h('span', { class: 'rc-gap' }), btn(t('records.resume_at', { n: job.next }), { icon: 'play', kind: 'mini', onclick: () => resume(id) }))));
    }
    if (job.film && job.film.state === 'error') {
      notice.append(h('div', { class: 'rc-note rc-bad' }, h('div', { class: 'rc-line' }, h('span', null, t('records.film_failed'), job.film.error && job.film.error !== 'canceled' ? `：${s2t(job.film.error)}` : ''), h('span', { class: 'rc-gap' }), btn(t('records.join_own'), { icon: 'join', kind: 'mini', onclick: () => joinJob(id) }))));
    }
    if (job.state === 'reused' && job.reused_from) {
      notice.append(h('p', { class: 'hint' }, t('records.reused_note'), ' ', h('a', { href: `#/history/${job.reused_from}` }, t('records.open_source'))));
    }
  }

  function drawMedia() {
    const list = newest();
    const film = job.film && job.film.file;
    const opts = [];
    if (film) opts.push({ id: 'film', label: t('records.film') });
    for (const r of list) opts.push({ id: r.uid, label: r.block != null ? t('records.block_n', { n: r.block }) : t('records.result') });
    if (!opts.some((o) => o.id === pickKey)) pickKey = opts.length ? (film ? 'film' : opts[opts.length - 1].id) : '';
    picks.set(opts, pickKey);
    show(picks.el, opts.length > 1);
    const res = pickKey === 'film' ? null : list.find((r) => r.uid === pickKey);
    const file = res ? res.video : film || job.final;
    const views = [{ id: 'pair', label: t(res && res.source ? 'records.with_source' : 'records.result') }];
    if (res && res.white) views.push({ id: 'white', label: t('records.white') });
    if (res && res.compare) views.push({ id: 'compare', label: t('records.cmp_file') });
    if (!views.some((v) => v.id === mode)) mode = 'pair';
    modes.set(views, mode);
    show(modes.el, views.length > 1);

    let items = [];
    let lead = 0;
    if (file && !(res && res.gone)) {
      const me = { file, kind: 'video', caption: res ? t('records.result') : t('records.film'), offset: 0 };
      if (mode === 'compare') items = [{ file: res.compare, kind: 'video', caption: t('records.cmp_file'), offset: 0 }];
      else if (mode === 'white') { items = [{ file: res.white, kind: 'video', caption: t('records.white'), offset: 0 }, me]; lead = 1; } else if (res && res.source) { items = [{ file: res.source, kind: 'video', caption: t('records.source'), offset: 0 }, me]; lead = 1; } else if (job.ws === 'fl' && res) {
        const c = job.draft.cards || {};
        const f = job.draft.form;
        const first = f.first ? c[`image:${f.first}`] : null;
        const end = f.last ? c[`image:${f.last}`] : null;
        const pic = (x, cap) => (x && !x.gone ? [{ file: x.file, kind: 'image', caption: cap, offset: 0 }] : []);
        items = [...pic(first, t('records.first_frame')), me, ...pic(end, t('records.last_frame'))];
        lead = items.indexOf(me);
      } else items = [me];
    }
    const key = JSON.stringify([items.map((i) => [i.file, i.caption]), lead, !!(res && res.gone), job.state]);
    if (key !== playerKey) { playerKey = key; putPlayer(items, lead, !!(res && res.gone)); }

    txt(facts, res ? [t('records.sec', { n: num(res.seconds, 2) }), t('records.frames_n', { n: res.frames }), res.size, res.preset, t('records.seed_n', { n: res.seed }), res.elapsed ? t('records.took', { time: fmtDur(res.elapsed) }) : '', res.bytes ? fmtBytes(res.bytes) : '', res.edited ? t('records.edited') : ''].filter(Boolean).join(' · ') : '');
    clear(acts);
    if (file) acts.append(downloadLink(file, `${fileTitle(job)}${res && res.block != null ? `_${res.block}` : ''}.${file.path.split('.').pop()}`, { cls: 'btn mini' }));
    acts.append(btn(t('records.again'), { icon: 'refresh', title: t('records.again_hint'), onclick: (e) => busy(e.currentTarget, rerun(id, 'new')) }));
    if (!job.error) acts.append(btn(t('records.reuse'), { icon: 'restore', title: t('records.reuse_hint'), onclick: (e) => busy(e.currentTarget, reuse(asRow(job))) }));
    if (file) {
      if (res && !res.saved) acts.append(btn(t('records.save_output'), { icon: 'save', title: t('records.save_output_hint'), onclick: (e) => busy(e.currentTarget, run(async () => { await post(`/api/jobs/${id}/save`, { uid: res.uid }); toast(t('records.saved_output'), { kind: 'ok' }); load(); })) }));
      acts.append(btn(t('records.use'), { icon: 'plus', onclick: () => useFile(file, { name: `${fileTitle(job)}.mp4` }) }), btn(t('records.use_last'), { icon: 'image', onclick: (e) => busy(e.currentTarget, useFrame(file, 'last')) }));
      if (items.length > 1) acts.append(btn(t('records.fullscreen'), { icon: 'fullscreen', onclick: () => { if (player) player.pause(); openViewer([{ file, title: jobTitle(job) }], 0, { fullscreen: true }); } }));
    }
    if (canJoin(asRow(job))) acts.append(btn(t('records.join_own'), { icon: 'join', onclick: (e) => busy(e.currentTarget, joinJob(id)) }));
    if (res && res.note) acts.append(h('span', { class: 'hint', role: 'status' }, res.note));
  }
  async function putPlayer(items, lead, gone) {
    const key = playerKey;
    if (player) { player.unmount(); player = null; }
    clear(stage);
    if (!items.length) {
      if (gone) stage.append(emptyBox('warn', t('records.file_gone'), t('records.file_gone_hint')));
      else if (ACTIVE.has(job.state)) stage.append(emptyBox('film', t('records.not_yet')));
      else stage.append(emptyBox('film', t('records.no_result')));
      return;
    }
    const mount = (await loadPlayer()) || plainPlayer;
    if (dead || key !== playerKey) return;
    player = mount(stage, { items, main: lead, view: items.length === 2 ? 'side' : items.length > 2 ? 'side' : 'single', onView: () => {} });
  }

  function drawReview() {
    if ((unsent !== null || review.contains(document.activeElement)) && review.childElementCount) return;
    clear(review);
    show(review.parentElement, !!job.final || !!(job.results || []).length || !!job.rating || !!job.note);
    const push = async (change) => { txt(saved, t('records.saving')); const ok = await meta(change); if (ok && xp && change.fav == null) since = xp.updated; txt(saved, t(ok ? 'records.saved' : 'records.not_saved')); tellLearnt(); return ok; };
    const fav = btn(t('records.fav'), { icon: 'star', onclick: () => { const on = !job.fav; push({ fav: on }); mark(fav, on); } });
    const mark = (b, on) => { b.classList.toggle('on', !!on); b.setAttribute('aria-pressed', String(!!on)); };
    mark(fav, job.fav);
    const stars = rateBar(() => job.rating || 0, (v) => push({ rating: v }));
    const note = h('textarea', { class: 'area rc-text', rows: 3, maxlength: 2000, placeholder: t('records.note_ph'), 'aria-label': t('records.note'), value: job.note || '' });
    let going = null;       // the note that is on its way
    const keep = debounce(async () => {
      const words = unsent;
      if (words === null || words === going) return;
      going = words;
      const ok = words === (job.note || '') || await push({ note: words });
      if (going === words) going = null;
      if (ok && unsent === words) { unsent = null; txt(saved, t('records.saved')); }
    }, 900);
    sendNote = () => { if (unsent !== null) { keep(); keep.flush(); } };       // also a note whose last save failed
    note.addEventListener('input', () => { unsent = note.value; txt(saved, t('records.saving')); keep(); });
    note.addEventListener('blur', sendNote);
    const learnt = h('span', { role: 'status' });
    tellLearnt = () => txt(learnt, learntText());
    tellLearnt();
    review.append(h('div', { class: 'rc-line' }, h('h3', null, t('records.review')), h('span', { class: 'rc-gap' }), fav), stars, note, saved,
      h('p', { class: 'hint' }, learnt, ' ', h('a', { href: '#/experience' }, t('records.rate_link'))));
  }
  /** What the AI makes of this rating, or what it still needs. */
  function learntText() {
    const note = (job.note || '').trim();
    if (!job.rating) return t(note ? 'records.rate_need_score' : 'records.rate_hint');
    if (!note) return t('records.rate_need_note');
    if (!xp) return t('records.rate_hint');
    if (!xp.llm) return t('records.rate_no_llm');
    if (since !== null && since === xp.updated && !xp.auto) return t('records.rate_manual');
    if (xp.state !== 'idle' || (since !== null && since === xp.updated && !xp.error)) return t('records.rate_soon');
    const rule = xp.rules.find((r) => r.jobs.includes(id));
    return rule ? t('records.rate_learnt', { rule: s2t(rule.text) }) : t('records.rate_hint');
  }
  async function loadXp() {
    try { xp = await get('/api/experience'); } catch { return; }
    if (!dead) tellLearnt();
  }

  function drawParams() {
    const d = job.draft || { form: {}, models: {}, cards: {} };
    const f = d.form;
    const eff = (job.check && job.check.effective) || {};
    const n = (job.check && job.check.numbers) || {};
    clear(params);
    const add = (label, value, mono) => { if (value !== '' && value != null) params.append(h('span', null, label, h('b', { class: mono ? 'rc-mono' : '' }, String(value)))); };
    add(t('records.fact.preset'), presetName(f.preset, eff.preset_name));
    const film = job.plan && !job.plan.whole && (job.results || []).length > 1 ? job.results.reduce((a, r) => a + (r.seconds || 0), 0) : 0;   // the numbers are those of one block
    add(t('records.fact.seconds'), film ? t('records.sec', { n: num(film, 2) }) : n.seconds ? t('records.sec', { n: num(n.seconds, 2) }) : f.seconds);
    add(t('records.fact.size'), n.size);
    add(t('records.fact.audio'), eff.audio && has(`records.audio.${eff.audio}`) ? t(`records.audio.${eff.audio}`) : eff.audio);
    add(t('records.fact.steps'), f.steps || n.steps);
    add(t('records.fact.sampler'), f.sampler);
    add(t('records.fact.cfg'), f.cfg || eff.cfg);
    add(t('records.fact.window'), n.windowed ? t('records.windows_n', { n: (n.windows || []).length }) : '');
    add(t('records.fact.checkpoint'), d.models.checkpoint, true);
    for (const l of (job.sent && job.sent.loras) || []) add('LoRA', `${l.lora} × ${num(l.strength)}`, true);
    add(t('records.fact.triggers'), job.sent && job.sent.triggers);
    if (job.prompt && job.prompt.skill) add(t('records.fact.skill'), [job.prompt.skill, job.prompt.version, job.prompt.profile].filter(Boolean).join(' '));
    add(t('records.fact.versions'), [job.app_version, job.plugin_version && `Easy H3 ${job.plugin_version}`].filter(Boolean).join(' / '));
    clear(cards);
    for (const key of Object.keys(d.cards || {}).sort()) {
      const c = d.cards[key];
      const kind = key.split(':')[0];
      const pic = h('button', { type: 'button', class: 'rc-mini', title: c.name });
      setPoster(pic, c.file, { kind, w: 160, gone: c.gone });
      if (c.gone) pic.disabled = true;
      pic.addEventListener('click', () => openViewer([{ file: c.file, kind, title: c.name, name: c.name }]));
      cards.append(h('figure', { class: 'rc-cardx' }, pic, h('figcaption', null, h('b', null, cardLabel(key)), h('span', null, c.name))));
    }
    if (job.check && (job.check.issues || []).some((i) => i.level !== 'block')) {
      cards.append(h('details', { class: 'rc-det rc-full2' }, h('summary', null, t('records.warnings_then', { n: job.check.issues.length })), issueList(job.check.issues)));
    }
  }

  function drawText() {
    const f = (job.draft && job.draft.form) || {};
    const sent = (job.sent && job.sent.md_text) || '';
    const md = sent || (f.md && f.md.text) || '';
    const wish = job.prompt && job.prompt.job && job.draft.ai ? String(job.draft.ai.wish || '').trim() : '';
    const sig = JSON.stringify([f.prompt, f.neg, md, wish]);
    if (text.dataset.sig === sig) return;
    text.dataset.sig = sig;
    clear(text);
    if (wish) text.append(h('div', { class: 'rc-line' }, h('h3', null, t('records.wish'))), h('div', { class: 'rc-prose' }, wish));
    if (f.prompt || !md) {
      const parts = String(f.prompt || '').split('||').map((x) => x.trim());
      text.append(h('div', { class: 'rc-line' }, h('h3', null, t('records.prompt')), h('span', { class: 'rc-gap' }), f.prompt ? copyButton(() => f.prompt) : null));
      if (!f.prompt) text.append(h('p', { class: 'hint' }, t('records.no_prompt')));
      else parts.forEach((p, i) => { if (parts.length > 1) text.append(h('div', { class: 'flabel' }, t('records.part_n', { n: i + 1 }))); text.append(h('div', { class: 'rc-prose' }, p)); });
      if (job.sent && job.sent.triggers) text.append(h('p', { class: 'hint' }, t('records.triggers_note', { words: job.sent.triggers })));
    }
    if (f.neg) text.append(h('div', { class: 'rc-line' }, h('h3', null, t('records.neg'))), h('div', { class: 'rc-prose' }, f.neg));
    if (md) text.append(h('details', { class: 'rc-det' }, h('summary', null, t('records.md_text')), h('div', { class: 'row' }, copyButton(() => md)), h('pre', null, md)));
  }

  let blockView = null;
  let blockKey = '';
  async function drawBlocks() {
    if (job.kind !== 'md') { show(blocks, false); return; }
    show(blocks, true);
    const states = {};
    for (const n of (job.draft.film && job.draft.film.picks) || []) states[n] = 'idle';
    for (const r of newest()) if (typeof r.block === 'number') states[r.block] = { state: 'done', detail: `${num(r.seconds, 2)} s · ${fmtDur(r.elapsed || 0)}` };
    if (job.error && job.error.block != null) states[job.error.block] = { state: 'error', detail: job.error.title };
    const p = job.progress;
    if (ACTIVE.has(job.state) && p && p.block != null) states[p.block] = 'run';
    if (blockView && blockView.update) { blockView.update({ states }); return; }
    const md = (job.sent && job.sent.md_text) || job.draft.form.md.text;
    if (blockKey === md) return;
    blockKey = md;
    try {
      const [m, plan] = await Promise.all([import('../films/blocks.js'), post('/api/md/plan', { text: md, draft: null })]);
      if (dead) return;
      clear(blocks);
      const box = h('div', null);
      blocks.append(h('div', { class: 'panel rc-dwide' }, h('h3', null, t('records.blocks')), box));
      blockView = m.mountBlocks(box, {
        plan, states, picks: job.draft.film && job.draft.film.picks, cards: job.draft.cards, edits: job.draft.form.md.edits,
        onSelect: (n) => { const r = newest().find((x) => x.block === n); if (r) { pickKey = r.uid; mode = 'pair'; drawMedia(); } },
      });
    } catch {
      clear(blocks);
      blockView = null;
    }
  }

  function drawTech() {
    const open = [...techBox.querySelectorAll('details[open]')].map((d) => d.dataset.k);
    clear(techBox);
    techBox.append(h('div', { class: 'row' }, btn(t('records.workflow'), { icon: 'download', onclick: () => exportWorkflow(id) })), h('p', { class: 'hint' }, t('records.tech_hint')));
    const json = (k, label, value) => {
      const d = h('details', { class: 'rc-det', 'data-k': k }, h('summary', null, label));
      const fillIt = () => { if (d.open && d.childElementCount === 1) { const s = JSON.stringify(value, null, 2); d.append(h('div', { class: 'row' }, copyButton(() => s)), h('pre', null, s)); } };
      d.addEventListener('toggle', fillIt);
      techBox.append(d);
      if (open.includes(k)) { d.open = true; fillIt(); }
    };
    if (job.sent && job.sent.prompt && Object.keys(job.sent.prompt).length) json('api', t('records.api_json'), job.sent.prompt);
    if ((job.results || []).length) json('rec', t('records.records_json'), job.results.map((r) => r.record));
    if ((job.runs || []).length) {
      const d = h('details', { class: 'rc-det', 'data-k': 'runs' }, h('summary', null, t('records.runs', { n: job.runs.length })));
      const tb = h('tbody', null, job.runs.map((r) => h('tr', null, h('td', null, r.block == null ? '-' : String(r.block)), h('td', null, has(`records.run.${r.state}`) ? t(`records.run.${r.state}`) : r.state), h('td', null, when(r.created)), h('td', null, r.ended ? fmtDur((r.ended - r.created) / 1000) : ''), h('td', { class: 'rc-mono' }, r.prompt_id))));
      d.append(h('div', { class: 'rc-scroll' }, h('table', { class: 'rc-table' }, h('thead', null, h('tr', null, ['run_block', 'run_state', 'run_start', 'run_time', 'run_id'].map((k) => h('th', null, t(`records.${k}`))))), tb)));
      d.open = open.includes('runs');
      techBox.append(d);
    }
  }

  load();
  loadXp();
  const offs = [
    events.on('experience', loadXp),
    events.on('job', (r) => {
      if (r.id !== id || !job) return;
      if (r.rev !== job.rev || r.state !== job.state) reload();
      else if (r.progress) { job.progress = r.progress; drawNotice(); }
    }),
    events.on('progress', (d) => { if (d.id === id && job) { job.progress = d.progress; job.done_blocks = job.done_blocks || newest().map((x) => x.block); drawNotice(); } }),
    events.on('result', (d) => { if (d.id === id) reload(); }),
    events.onReset(load),
  ];
  return {
    id,
    unmount() {
      sendNote();
      dead = true;
      reload.cancel();
      offs.forEach((off) => off && off());
      if (player) player.unmount();
      if (blockView) blockView.unmount();
      root.remove();
    },
  };
}

/** The fields of a JobRow that menus and buttons read, taken from a complete Job. */
export function asRow(job) {
  const done = [...new Set((job.results || []).map((r) => r.block).filter((b) => b != null))];
  const total = job.kind === 'single' ? 0 : ((job.draft.film && job.draft.film.picks) || []).length || (job.check && job.check.film ? job.check.film.blocks.length : done.length);
  return { ...job, done_blocks: done, blocks: total, film_state: job.film ? job.film.state : 'none' };
}
