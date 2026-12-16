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
