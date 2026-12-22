// 模型經驗: the hand-written part, which nothing overwrites, and the rules condensed from the ratings.
import { h, clear, debounce } from '../core/dom.js';
import { get, post, patch } from '../core/api.js';
import * as events from '../core/events.js';
import { t } from '../core/i18n.js';
import { s2t } from '../core/s2t.js';
import { ask, busy, toast } from '../core/ui.js';
import { btn, show, txt, emptyBox, errorBox, loadingBox, fail, openHash, when } from '../records/common.js';

const WAIT = 800, RETRY = 5000;

export function mount(el) {
  let data = null, rev = 0, typed = false, saving = null, clash = false, dead = false, failed = false, asked = 0;

  const root = h('div', { class: 'rc xp' });
  const state = h('div');
  const unused = h('div', { class: 'rc-note', role: 'status', hidden: true }, t('xp.off'));
  const body = h('div', { hidden: true });
  const toggle = (key, label, hint) => {
    const box = h('input', { type: 'checkbox', onchange: () => send({ [key]: box.checked }).then((ok) => { if (!ok) paint(); }) });
    return { box, el: h('div', null, h('label', { class: 'switch' }, box, label), h('p', { class: 'hint' }, hint)) };
  };
  const use = toggle('use', t('xp.use'), t('xp.use_hint'));
  const auto = toggle('auto', t('xp.auto'), t('xp.auto_hint'));

  // ---- by hand
  const mine = h('textarea', { class: 'area xp-mine', rows: 7, placeholder: t('xp.mine_ph'), 'aria-label': t('xp.mine') });
  const saved = h('small', { class: 'rc-saved', role: 'status' });
  const count = h('small', { class: 'hint xp-count' });
  const other = h('div', { class: 'xp-clash', role: 'alert', hidden: true }, h('p', { class: 'hint warn' }, t('xp.clash')),
    h('div', { class: 'row' }, btn(t('xp.clash_mine'), { onclick: () => { clash = false; store(); } }),
      btn(t('xp.clash_other'), { onclick: () => { clash = false; typed = false; txt(saved, ''); paint(); load(); } })));
  const later = debounce(() => store(), WAIT);
  const again = debounce(() => store(), RETRY);
  mine.addEventListener('input', () => { typed = true; txt(saved, t('records.saving')); counted(); if (!clash) later(); });
  mine.addEventListener('blur', () => later.flush());
  const counted = () => txt(count, `${mine.value.length} / ${data ? data.limits.manual : ''}`);

  /** Saves the text; one request at a time, and again when something was typed meanwhile. */
  async function store() {
    while (saving) await saving;
    if (!typed || clash) return !typed;
    const text = mine.value;
    saving = (async () => {
      try {
        const next = await patch('/api/experience', { manual: text, manual_rev: rev }, { keepalive: true });
        failed = false;
        rev = next.manual_rev;
        if (mine.value === text) { typed = false; txt(saved, t('records.saved')); }
        take(next);
        return true;
      } catch (err) {
        const now = err.status === 409 && err.details && err.details.current;
        if (now) { rev = now.manual_rev; clash = true; data = now; paint(); }
        txt(saved, t('records.not_saved'));
        if (!now) {
          if (!failed || dead) fail(err);
          failed = true;
          if (!dead && (!err.status || err.status >= 500)) again();      // the text is only in this page until it works
        }
        return false;
      }
    })();
    const ok = await saving;
    saving = null;
    if (ok && typed) later();
    return ok;
  }

  // ---- condensed
  const rules = h('ul', { class: 'xp-rules' });
  const none = h('div');
  const line = h('span', { class: 'hint', role: 'status' });
  const bad = h('p', { class: 'hint bad', role: 'alert', hidden: true });
  const now = btn(t('xp.update'), { icon: 'refresh', onclick: () => busy(now, act(() => post('/api/experience/update', {}))) });
  const others = h('ul', { class: 'xp-others' });
  const otherBox = h('div', { class: 'panel' }, h('h2', null, t('xp.others')), h('p', { class: 'ph' }, t('xp.others_hint')), others);

  body.append(unused,
    h('div', { class: 'panel' }, h('div', { class: 'rc-line' }, h('h2', null, t('xp.mine')), h('span', { class: 'rc-gap' }), saved),
      h('p', { class: 'ph' }, t('xp.mine_hint')), mine, count, other),
    h('div', { class: 'panel' }, h('div', { class: 'rc-line' }, h('h2', null, t('xp.rules')), h('span', { class: 'rc-gap' }), now),
      h('p', { class: 'ph' }, t('xp.rules_hint')), line, bad, rules, none),
    otherBox,
    h('div', { class: 'panel xp-switches' }, use.el, auto.el));
  root.append(h('h1', { class: 'vh' }, t('shell.nav.experience')), h('p', { class: 'vs' }, t('xp.sub')), state, body);
  el.append(root);

  async function act(fn) {
    try { take(await fn()); return true; } catch (err) { fail(err); return false; }
  }
  const send = (change) => act(() => patch('/api/experience', change));

  function take(next) {
    if (dead || (data && next.rev < data.rev)) return;       // an older answer that arrived late
    data = next;
    paint();
  }

  async function one(rule, action) {
    if (action === 'delete' && !(await ask({ title: t('xp.del_title'), body: `${s2t(rule.text)}\n\n${t('xp.del_text')}`,
      buttons: [{ id: 'cancel', label: t('shell.cancel'), kind: 'ghost' }, { id: 'ok', label: t('shell.delete'), kind: 'danger' }] }).then((r) => r && r !== 'cancel'))) return;
    const send1 = () => act(() => post(`/api/experience/rules/${rule.id}`, { action, text: s2t(rule.text) }));
    if (action !== 'mine') { await send1(); return; }
    later.cancel();
    if (!(await store())) return;                            // text that is still being typed goes first
    const move = send1();
    saving = move;                                           // text typed from here on is saved after the new line is in it
    const ok = await move;
    if (saving === move) saving = null;
    if (typed) {
      if (ok && data.manual_rev === rev + 1) {
        const at = [mine.selectionStart, mine.selectionEnd];
        rev = data.manual_rev;
        mine.value += `\n${data.manual.split('\n').pop()}`;
        mine.setSelectionRange(...at);
        counted();
      }
      later();
    }
    if (ok) toast(t('xp.moved'), { kind: 'ok' });
  }

  function paint() {
    if (!data) return;
    clear(state);
    body.hidden = false;
    if (!typed) { rev = data.manual_rev; if (mine.value !== data.manual) mine.value = data.manual; }
    mine.maxLength = data.limits.manual;
    counted();
    other.hidden = !clash;
    show(unused, !data.use);
    use.box.checked = data.use;
    auto.box.checked = data.auto;
    const works = data.state !== 'idle';
    now.disabled = works || !data.llm;
    show(now, data.count > 0 || data.rules.length > 0);
    now.title = data.llm ? '' : t('xp.no_llm');
    txt(line, !data.llm ? t('xp.no_llm') : works ? t(`xp.state.${data.state}`)
      : data.updated ? t('xp.status', { n: data.count, when: when(data.updated) }) : t('xp.never'));
    show(line, works || !!data.updated || (!data.llm && data.rules.length > 0));
    show(bad, !!data.error && !works);
    txt(bad, data.error);
    clear(rules).append(...data.rules.map((r) => h('li', null,
      h('div', { class: 'xp-text' }, h('span', null, s2t(r.text)), h('div', { class: 'xp-from' }, h('span', { class: 'badge b-mut' }, t(`xp.scope.${r.scope}`)),
        r.jobs.slice(-3).map((id, i, all) => h('a', { class: 'hint', href: `#/history/${id}` }, t('xp.from', { n: all.length > 1 ? i + 1 : '' }).trim())))),
      h('div', { class: 'xp-acts' }, btn(t('xp.keep'), { icon: 'edit', title: t('xp.keep_hint'), onclick: (e) => busy(e.currentTarget, one(r, 'mine')) }),
        btn(t('shell.delete'), { icon: 'trash', only: true, onclick: () => one(r, 'delete') })))));
    show(rules, data.rules.length > 0);
    clear(none);
    if (!data.rules.length && !works) none.append(emptyBox('learn', t('xp.empty'), t(!data.llm ? 'xp.no_llm' : data.count ? 'xp.empty_notes' : 'xp.empty_hint'),
      data.llm ? btn(t('xp.to_history'), { kind: '', onclick: () => openHash('history') }) : btn(t('xp.to_settings'), { kind: '', onclick: () => openHash('settings') })));
    show(otherBox, data.other.length > 0);
    clear(others).append(...data.other.map((x) => h('li', null, s2t(x))));
  }

  async function load(fresh) {
    const turn = ++asked;                                    // only the newest question counts
    try {
      const next = await get('/api/experience');
      if (dead || turn !== asked) return;
      if (fresh === true) data = null;                       // the server started again: its numbers may be lower
      take(next);
    } catch (err) {
      if (!dead && !data) clear(state).append(errorBox(err, load));
    }
  }
  state.append(loadingBox());
  load();
  const offs = [events.on('experience', load), events.onReset(() => load(true))];
  const leave = () => later.flush();
  window.addEventListener('pagehide', leave);
  document.addEventListener('visibilitychange', leave);
  return {
    unmount() {
      later.cancel();
      again.cancel();
      dead = true;
      if (typed) store();                                    // also text whose last save failed
      window.removeEventListener('pagehide', leave);
      document.removeEventListener('visibilitychange', leave);
      offs.forEach((off) => off && off());
      root.remove();
    },
  };
}
