// 1.1-dev11 Settings > TVs and updates: pure helpers (tested in tvs11.test.js). Tabs of the one section card
// (TvsSection.svelte), its status line, and the scheduled TV update form (TvSchedule.svelte). No DOM, no fetch.

export const TABS = ['tvs', 'app', 'helper'];
export const TAB_KEY = 'zapp.tvsTab'; // sessionStorage: last open tab (this browser tab only)

/** stored tab name -> a valid tab ('tvs' when unknown) */
export const tabFrom = (v) => (TABS.includes(v) ? v : 'tvs');

/** tablist keyboard: ArrowLeft / ArrowRight wrap, Home / End; -> new index, or -1 (key not handled) */
export function tabKey(key, i, n) {
  if (key === 'ArrowRight') return (i + 1) % n;
  if (key === 'ArrowLeft') return (i - 1 + n) % n;
  if (key === 'Home') return 0;
  if (key === 'End') return n - 1;
  return -1;
}

/** GET /api/devices (or a Devices event) -> {n, ok, helper: 'on'|'off'|'none', next} for the status line.
 *  ok = TVs with a known app and nothing newer stored. prev keeps the schedule when an event has none. */
export function statusOf(j, prev = null) {
  const list = Array.isArray(j?.devices) ? j.devices : [];
  const h = j?.helper;
  const sched = j && 'schedule' in j ? j.schedule : prev ? { next_run: prev.next } : null;
  return {
    n: list.length,
    ok: list.filter((d) => d.app && !d.available).length,
    helper: !h || !h.token ? 'none' : h.connected ? 'on' : 'off',
    next: sched?.next_run ?? null,
  };
}

/** next_run {at: ISO with offset, tz} -> {date: 'YYYY-MM-DD', y, m, d, time: 'HH:MM', tz} in server wall time */
export function wall(nr) {
  const m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}:\d{2})/.exec(nr?.at || '');
  if (!m) return null;
  return { date: `${m[1]}-${m[2]}-${m[3]}`, y: +m[1], m: +m[2], d: +m[3], time: m[4], tz: nr.tz || '' };
}

/** status line parts -> [[i18n key, params], ...] (joined with ", " by the caller; 'settings.tvs.st.tvs' is a plural).
 *  fmt(next_run) -> text of the next scheduled update */
export function statusKeys(s, fmt = (nr) => nr.at) {
  if (!s) return [];
  return [
    ['settings.tvs.st.tvs', { count: s.n }],
    ['settings.tvs.st.ok', { m: s.ok }],
    [`settings.tvs.st.helper.${s.helper}`, {}],
    s.next ? ['settings.tvs.st.next', { when: fmt(s.next) }] : ['settings.tvs.st.noNext', {}],
  ];
}

// ---------- schedule form ----------
export const MODES = ['off', 'daily', 'weekly'];
export const VIAS = ['auto', 'app', 'helper'];
export const DAYS = [0, 1, 2, 3, 4, 5, 6]; // 0 = Monday (server rule)
export const TIME_RE = /^([01]\d|2[0-3]):[0-5]\d$/;
export const DEF = { mode: 'off', time: '03:00', days: [], via: 'auto', approve: true };

/** server value -> form copy (defaults filled) */
export const formOf = (s) => ({ ...DEF, ...(s || {}), days: Array.isArray(s?.days) ? [...s.days] : [] });

/** form -> {ok, body | errs}: errs = {time?, days?} i18n keys */
export function schedCheck(f) {
  const errs = {};
  if (!MODES.includes(f?.mode)) errs.mode = 'tvapp.sched.errMode';
  if (!TIME_RE.test(f?.time || '')) errs.time = 'tvapp.sched.errTime';
  const days = [...new Set((f?.days || []).filter((d) => Number.isInteger(d) && d >= 0 && d <= 6))].sort();
  if (f?.mode === 'weekly' && !days.length) errs.days = 'tvapp.sched.errDays';
  if (!VIAS.includes(f?.via)) errs.via = 'tvapp.sched.errVia';
  if (Object.keys(errs).length) return { ok: false, errs };
  return { ok: true, body: { mode: f.mode, time: f.time, days: f.mode === 'weekly' ? days : [], via: f.via, approve: !!f.approve } };
}

/** toggle one weekday in a days list (sorted copy) */
export const flipDay = (days, d) => (days.includes(d) ? days.filter((x) => x !== d) : [...days, d].sort());

/** hours / minutes until ts (s) from now (s) -> [key, params] ('tvapp.sched.in.min' | '.h' | '.d') */
export function untilKey(ts, now) {
  const s = Math.max(0, (ts || 0) - now);
  if (s < 3600) return ['tvapp.sched.in.min', { n: Math.max(1, Math.round(s / 60)) }];
  if (s < 86400 * 2) return ['tvapp.sched.in.h', { n: Math.round(s / 3600) }];
  return ['tvapp.sched.in.d', { n: Math.round(s / 86400) }];
}

// server skip reasons -> i18n keys (unknown ones, e.g. "helper: ...", are shown as sent)
export const REASONS = {
  'app version unknown': 'tvapp.sched.why.unknown',
  'update already running': 'tvapp.sched.why.running',
  'failed less than 1 h ago': 'tvapp.sched.why.failed',
  'helper not set up': 'tvapp.sched.why.noHelper',
  'helper offline': 'tvapp.sched.why.offline',
  'no path (waits for the TV to open)': 'tvapp.sched.why.noPath',
  'could not request': 'tvapp.sched.why.noReq',
};

/** last_run -> {sum: [key, params], skipped: [[key | null, text, n]]} */
export function lastRunKeys(l) {
  if (!l) return null;
  const sum =
    l.note === 'no stored app'
      ? ['tvapp.sched.res.noApk', {}]
      : l.note === 'nothing to do' || !l.requested
        ? ['tvapp.sched.res.nothing', {}]
        : ['tvapp.sched.res.asked', { n: l.requested, app: l.via?.app || 0, helper: l.via?.helper || 0, queued: l.via?.queued || 0 }];
  const skipped = Object.entries(l.skipped || {}).map(([k, n]) => [REASONS[k] || null, k, n]);
  return { sum, skipped, manual: l.trigger === 'manual' };
}

/** next_run -> "Thu, Dec 17, 03:00 UTC" in the SERVER's wall time (the schedule's own clock), loc = UI locale */
export function fmtWall(nr, loc) {
  const w = wall(nr);
  if (!w) return '';
  const day = new Date(Date.UTC(w.y, w.m - 1, w.d)).toLocaleDateString(loc || [], { weekday: 'short', month: 'short', day: 'numeric', timeZone: 'UTC' });
  return `${day}, ${w.time}${w.tz ? ' ' + w.tz : ''}`;
}

/** weekday name for a server day index (0 = Monday), loc = UI locale; style 'short' | 'long' */
export const dayName = (i, loc, style = 'short') =>
  new Date(Date.UTC(2024, 0, 1 + i)).toLocaleDateString(loc || [], { weekday: style, timeZone: 'UTC' }); // 2024-01-01 = Monday
