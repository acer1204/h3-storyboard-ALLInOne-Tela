// Tells the user that a job ended: mark in the title, optional sound, optional system notification.
import { get as sget, on as son } from '../core/store.js';
import { t } from '../core/i18n.js';
import { ACTIVE, RUNNING, jobTitle, learn, openHash, jobPart } from './common.js';

const K_NOTE = 'h3tela.notify';
const K_SOUND = 'h3tela.sound';
const K_LAST = 'h3tela.notified';
const MARK = /^(?:[✓✕] |\d{1,3}% )/;
let started = false;
let known = null;
let ended = '';
let audio = null;

export function notifyPrefs() {
  return { notify: localStorage.getItem(K_NOTE) === '1', sound: localStorage.getItem(K_SOUND) === '1' };
}

/** '' when system notifications can be used, else the reason as text. */
export function notifyBlocked() {
  if (!window.isSecureContext || !('Notification' in window)) return t('records.notify.insecure');
  if (Notification.permission === 'denied') return t('records.notify.denied');
  return '';
}

export async function setNotify(on) {
  if (on && notifyBlocked()) return false;
  if (on && Notification.permission !== 'granted' && (await Notification.requestPermission()) !== 'granted') return false;
  localStorage.setItem(K_NOTE, on ? '1' : '0');
  return true;
}

export function setSound(on) {
  localStorage.setItem(K_SOUND, on ? '1' : '0');
  if (on) beep(true);
}

function beep(good) {
  try {
    audio = audio || new (window.AudioContext || window.webkitAudioContext)();
    if (audio.state === 'suspended') audio.resume();
    const now = audio.currentTime;
    (good ? [660, 880] : [440, 330]).forEach((f, i) => {
      const osc = audio.createOscillator();
      const gain = audio.createGain();
      osc.frequency.value = f;
      gain.gain.setValueAtTime(0.0001, now + i * 0.16);
      gain.gain.exponentialRampToValueAtTime(0.12, now + i * 0.16 + 0.02);
      gain.gain.exponentialRampToValueAtTime(0.0001, now + i * 0.16 + 0.28);
      osc.connect(gain).connect(audio.destination);
      osc.start(now + i * 0.16);
      osc.stop(now + i * 0.16 + 0.3);
    });
  } catch { /* no sound device */ }
}

function title(running) {
  const base = document.title.replace(MARK, '');
  let mark = '';
  if (ended) mark = `${ended} `;
  else if (document.hidden && running) {
    const p = jobPart(running);
    mark = p == null ? '' : `${Math.round(p * 100)}% `;
  }
  if (document.title !== mark + base) document.title = mark + base;
}

function look() {
  const jobs = sget('jobs') || new Map();
  let running = null;
  const next = new Map();
  for (const row of jobs.values()) {
    next.set(row.id, row.state);
    if (RUNNING.has(row.state)) { running = row; if (notifyPrefs().notify) learn(row); }
    const before = known && known.get(row.id);
    if (before && ACTIVE.has(before) && !ACTIVE.has(row.state) && row.state !== 'canceled') finished(row);
  }
  known = next;
  title(running);
}

function finished(row) {
  const good = row.state !== 'error';
  if (document.hidden) ended = good ? '✓' : '✕';
  // several open tabs: only the first one makes a sound
  const stamp = `${row.id}:${row.ended || row.state}`;
  if (localStorage.getItem(K_LAST) === stamp) return;
  localStorage.setItem(K_LAST, stamp);
  const prefs = notifyPrefs();
  if (prefs.sound) beep(good);
  if (!prefs.notify || !document.hidden || notifyBlocked() || Notification.permission !== 'granted') return;
  try {
    const n = new Notification(t(good ? 'records.notify.done' : 'records.notify.error'), {
      body: row.error && row.error.title ? `${jobTitle(row)}\n${row.error.title}` : jobTitle(row), tag: row.id,
    });
    n.onclick = () => { window.focus(); openHash('history', row.id); n.close(); };
  } catch { /* phones allow it only from a service worker */ }
}

export function initNotify() {
  if (started) return;
  started = true;
  son('jobs', look);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) ended = ''; look(); });
  look();
}
