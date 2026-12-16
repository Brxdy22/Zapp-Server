// 1.1-dev9 ADB helper, pure helpers for Settings > ADB helper (HelperSettings.svelte, lazy chunk; tested in
// helper13.test.js). The helper is a small container on the LAN that installs the TV app by adb; this server
// only queues jobs for it. Nothing here keeps the helper secret: it lives in the card's local state only.
import { agoKey } from './tvapp.js';

export const MIN_H = 1;
export const MAX_H = 72;
export const POLL_MS = 10000; // card status refresh, only while the card is on screen and the tab is shown
export const SAVE_MS = 700; // deadline input debounce

/** deadline hours 1..72 (whole number) -> number, else null */
export function okHours(v) {
  const s = String(v ?? '').trim();
  if (!/^\d{1,2}$/.test(s)) return null;
  const n = Number(s);
  return n >= MIN_H && n <= MAX_H ? n : null;
}

/** card poll delay: only while the card is visible on screen and the tab is shown, else 0 (no poll) */
export const cardPollMs = (seen, hidden) => (seen && !hidden ? POLL_MS : 0);

/** helper connection line -> [i18n key, params] */
export function connKey(h, now) {
  if (!h || !h.last_seen) return ['helper.st.never', {}];
  const seen = agoKey(h.last_seen, now);
  return [h.connected ? 'helper.st.on' : 'helper.st.off', { seen: seen }];
}

/** one TV of the helper's list -> {reach: i18n key, adb: [key, params] of the last adb ok} */
export const tvLine = (tv, now) => ({
  reach: tv?.reachable ? 'helper.tv.reach' : 'helper.tv.noReach',
  adb: tv?.last_adb_ok ? agoKey(tv.last_adb_ok, now) : ['helper.tv.adbNever', {}],
});

/** token block state: 'none' | 'set' (exists) | 'new' (just made: secret shown once) */
export const tokState = (tok, secret) => (secret ? 'new' : tok?.exists ? 'set' : 'none');

/** trailing debounce with cancel (no timer left after cancel / unmount) */
export function debounce(fn, ms) {
  let id = 0;
  const call = (...a) => {
    clearTimeout(id);
    id = setTimeout(() => {
      id = 0;
      fn(...a);
    }, ms);
  };
  call.cancel = () => {
    clearTimeout(id);
    id = 0;
  };
  call.pending = () => !!id;
  return call;
}

// ---- 1.1-dev12 keep checking TV connections (setting helperKeepalive; the helper probes connect-only) ----
export const INTERVALS = [5, 10, 15, 30, 60];
export const KA_DEFAULT = { enabled: false, intervalMin: 15, quiet: null };
const HHMM = /^([01]\d|2[0-3]):[0-5]\d$/;

/** "HH:MM" 24 h -> true */
export const okTime = (v) => typeof v === 'string' && HHMM.test(v);

/** server value -> form state {enabled, interval, useQuiet, from, to} (defaults for anything missing / odd) */
export function kaForm(v) {
  const k = v && typeof v === 'object' ? v : KA_DEFAULT;
  const q = k.quiet && okTime(k.quiet.from) && okTime(k.quiet.to) ? k.quiet : null;
  return {
    enabled: k.enabled === true,
    interval: INTERVALS.includes(k.intervalMin) ? k.intervalMin : 15,
    useQuiet: !!q,
    from: q ? q.from : '23:00',
    to: q ? q.to : '07:00',
  };
}

/** form state -> PUT value, or null when the quiet hours are bad (bad time, or start = end) */
export function kaBody(f) {
  const interval = Number(f?.interval);
  if (!INTERVALS.includes(interval)) return null;
  let quiet = null;
  if (f.useQuiet) {
    if (!okTime(f.from) || !okTime(f.to) || f.from === f.to) return null;
    quiet = { from: f.from, to: f.to };
  }
  return { enabled: !!f.enabled, intervalMin: interval, quiet };
}

/** same value (no Save needed) */
export const kaSame = (a, b) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null);

const DETAIL = { 'adb refused': 'refused', 'no route/timeout': 'noRoute', unauthorized: 'unauth', offline: 'offline' };
const SKIP = { quiet: 'quiet', playing: 'playing', 'in use': 'inUse', job: 'job' };

/** one TV's probe info -> {checked: [key, params] | null, note: i18n key | ''} (checked = last probe time) */
export function tvProbe(tv, now, busy) {
  const checked = tv?.last_probe ? agoKey(tv.last_probe, now) : null;
  let note = '';
  if (tv?.skip && SKIP[tv.skip]) note = 'helper.tv.skip.' + SKIP[tv.skip];
  else if (Array.isArray(busy) && busy.includes(tv?.device_id)) note = 'helper.tv.skip.playing';
  else if (tv?.detail && DETAIL[tv.detail]) note = 'helper.tv.why.' + DETAIL[tv.detail];
  return { checked, note };
}

/** helper too old for keepalive (it ignores the config): 1.1-dev9 .. dev11 */
export const kaOld = (v) => typeof v === 'string' && /^1\.1-dev(9|10|11)$/.test(v);
