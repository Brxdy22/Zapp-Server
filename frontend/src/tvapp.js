// TV app updates (1.1-dev4), pure helpers (tested in tvapp.test.js): upload form checks for Settings > TV app
// (TvAppSettings.svelte) and the per-device update status line in Settings > Devices (Devices.svelte).

export const VER_RE = /^\d{1,4}(\.\d{1,4}){1,3}$/;
export const MAX_APK = 80 * 1024 * 1024; // server limit (413 above it)

/** versionName like 1.1 or 1.1.1 (the TV compares it with its own). */
export const okVersion = (v) => VER_RE.test(String(v ?? '').trim());

/** A picked file looks like an APK (name + size); the server checks the bytes. */
export const okApk = (f) => !!f && /\.apk$/i.test(f.name || '') && f.size > 0 && f.size <= MAX_APK;

/** bytes -> "12.3 MB" (one decimal, MB = 1024²). */
export const fmtSize = (b) => (Number.isFinite(b) && b >= 0 ? `${(b / 1048576).toFixed(1)} MB` : '');

/** first 12 hex chars of a sha256 */
export const shortSha = (s) => (typeof s === 'string' ? s.slice(0, 12) : '');

// 1.1-dev6 update progress (Settings > Devices, UpdateProgress.svelte). Server run states (devices.py):
// requested -> waiting (TV got the request, starts when nothing plays) | permission (TV needs "install unknown
// apps") -> downloading (pct) -> verifying -> awaiting-approval (1.1-dev7, TV 1.1.1+: Approve in Zapp or on the TV)
// -> awaiting-confirm -> installing (later TV builds) -> installed | failed | cancelled (admin Cancel).
export const STEPS = ['requested', 'waiting', 'downloading', 'verifying', 'approval', 'confirm', 'installing', 'installed'];
const STEP_OF = {
  requested: 0,
  waiting: 1,
  permission: 1,
  downloading: 2,
  verifying: 3,
  'awaiting-approval': 4,
  'awaiting-confirm': 5,
  installing: 6,
  installed: 7,
};
// 1.1-dev9 ADB helper runs (status.helper set) add one active state: helper-installed (helper said installed,
// waits for the TV to check in). Their own short step list, HSTEPS.
const ACTIVE = ['requested', 'waiting', 'permission', 'downloading', 'verifying', 'awaiting-approval', 'awaiting-confirm', 'installing', 'helper-installed'];
export const HSTEPS = ['queued', 'waittv', 'installing', 'checkin', 'installed'];
const HSTEP_OF = { requested: 0, waiting: 1, installing: 2, 'helper-installed': 3, installed: 4 };
/** the run is an ADB helper run */
export const isHelper = (st) => !!st?.helper;
/** helper run that waits (queued / TV offline): slow poll; installing / helper-installed: fast poll */
const hslow = (st) => isHelper(st) && active(st) && (st.state === 'requested' || st.state === 'waiting');

/** a run still under way (not finished); stale runs count too (they may answer later) */
export const active = (st) => !!st && !st.finished && ACTIVE.includes(st.state);
/** a device still on its way: update asked without a run yet, or an active run */
export const pending = (d) => !!d && ((d.requested && !d.status) || active(d.status));
export const anyPending = (list) => Array.isArray(list) && list.some(pending);

/** index into STEPS of the current step (failed: the step it failed in, from st.last; unknown: -1) */
export function stepOf(st) {
  if (!st) return -1;
  if (isHelper(st)) {
    const k = st.state === 'failed' || st.state === 'cancelled' ? st.last : st.state;
    return HSTEP_OF[k] ?? -1;
  }
  if (st.state === 'failed' || st.state === 'cancelled') return STEP_OF[st.last] ?? -1;
  return STEP_OF[st.state] ?? -1;
}

/** progress bar: {mode: 'det'|'ind'|'done'|'fail'|'idle', pct} -- determinate only when the TV sent a pct */
export function barOf(st) {
  if (!st) return { mode: 'idle', pct: 0 };
  if (st.state === 'installed') return { mode: 'done', pct: 100 };
  if (st.state === 'failed') return { mode: 'fail', pct: 100 };
  if (st.state === 'cancelled') return { mode: 'idle', pct: 0 };
  if (isHelper(st)) return st.state === 'installing' || st.state === 'helper-installed' ? { mode: 'ind', pct: 0 } : { mode: 'idle', pct: 0 };
  if (st.state === 'awaiting-approval' && !st.approved) return { mode: 'det', pct: 100 }; // downloaded: waits for a person
  if (st.stale || st.state === 'requested' || st.state === 'permission') return { mode: 'idle', pct: 0 };
  if (st.state === 'downloading' && Number.isFinite(st.pct)) return { mode: 'det', pct: Math.max(0, Math.min(100, st.pct)) };
  return { mode: 'ind', pct: 0 };
}

/** poll delay for GET /api/devices/updates: 2 s while a TV answers, 30 s while only silent ones wait, 0 = stop.
 *  u = {active, stale, hfast, hslow} (active / stale: TV runs, from the server or counted from the list; hfast /
 *  hslow: 1.1-dev9 helper runs installing or waiting for check-in / queued or waiting for the TV: 2 s / 10 s);
 *  hidden tab: always stop. */
export function pollMs(u, hidden) {
  if (hidden || !u) return 0;
  if (u.active > 0 || u.hfast > 0) return 2000;
  if (u.hslow > 0) return 10000;
  if (u.stale > 0) return 30000;
  return 0;
}

/** counts like the server's {active, stale}, from device rows (used right after a click, before the first poll);
 *  helper runs are left out (see hcounts) */
export function counts(list) {
  let a = 0, s = 0;
  for (const d of Array.isArray(list) ? list : []) {
    if (d.requested && !d.status) a++;
    else if (active(d.status) && !isHelper(d.status)) d.status.stale ? s++ : a++;
  }
  return { active: a, stale: s };
}

/** 1.1-dev9 open helper runs: {hfast: installing / waiting for check-in, hslow: queued / waiting for the TV} */
export function hcounts(list) {
  let hf = 0, hs = 0;
  for (const d of Array.isArray(list) ? list : []) if (isHelper(d.status) && active(d.status)) hslow(d.status) ? hs++ : hf++;
  return { hfast: hf, hslow: hs };
}

/** all poll counts from the rows alone */
export const allCounts = (list) => ({ ...counts(list), ...hcounts(list) });

/** poll counts after a GET /api/devices/updates answer j and the merged rows: the server's active count includes
 *  helper runs (never stale), so its TV-run part is capped by the rows' own count of TV runs */
export function srvCounts(j, list) {
  return { active: Math.min(Number(j?.active) || 0, counts(list).active), stale: Number(j?.stale) || 0, ...hcounts(list) };
}

/** deadline / time of day of a unix ts (s): time only when it is today, else short date + time */
export function clockOf(ts, now) {
  if (!Number.isFinite(ts) || ts <= 0) return '';
  const d = new Date(ts * 1000);
  const n = new Date((Number.isFinite(now) ? now : Date.now() / 1000) * 1000);
  const today = d.toDateString() === n.toDateString();
  return d.toLocaleString([], today ? { timeStyle: 'short' } : { dateStyle: 'short', timeStyle: 'short' });
}

/** status line of a helper run -> [i18n key, params] (status.stale is never set for these: no "No response") */
export function helperKey(st, now) {
  const h = st.helper || {};
  const until = clockOf(h.deadline, now);
  switch (st.state) {
    case 'requested':
      return h.offline ? ['devices.upd.h.offline', {}] : ['devices.upd.h.queued', { time: until }];
    case 'waiting':
      return h.offline ? ['devices.upd.h.offline', {}] : ['devices.upd.h.waiting', { time: until }];
    case 'installing':
      return ['devices.upd.h.installing', {}];
    case 'helper-installed':
      return ['devices.upd.h.installed', {}];
    case 'installed':
      if (st.via === 'helper-verified' || h.verified) return ['devices.upd.h.verified', {}];
      return st.target ? ['devices.upd.installedV', { v: String(st.target) }] : ['devices.upd.installed', {}];
    case 'failed':
      return st.detail ? ['devices.upd.failedWhy', { detail: String(st.detail) }] : ['devices.upd.failed', {}];
    case 'cancelled':
      return ['devices.upd.cancelled', {}];
    default:
      return null;
  }
}

/** "Update via helper" button: {show, ok, why} (why = i18n key of the reason it is off).
 *  hidden without a helper token or while a run is open (the row shows Cancel then) */
export function helperBtn(d, h) {
  if (!h?.token || !d || pending(d)) return { show: false, ok: false, why: '' };
  if (!d.available) return { show: true, ok: false, why: d.app ? 'devices.upd.upToDate' : 'devices.upd.unknownApp' };
  if (!h.connected) return { show: true, ok: false, why: 'devices.upd.h.whyOffline' };
  if (d.helper_tv == null) return { show: true, ok: false, why: 'devices.upd.h.whyNoTv' };
  return { show: true, ok: true, why: '' };
}

/** Fire TV hint: a helper run is queued or under way on a Fire TV */
export const fireHint = (d) => d?.helper_tv?.kind === 'fire' && isHelper(d.status) && active(d.status);

/** 1.1-dev13: final success of a run (state installed: by the TV, helper-verified or seen via the version the TV
 *  reports). UpdateProgress draws the green-check result for it. */
export const doneOk = (st) => !!st && st.state === 'installed';

/** 1.1-dev13: Devices row "Installed: TV app v" line. Hidden only while the row's UpdateProgress (upShown = drawn)
 *  shows the green result, so the version is not said twice; running / failed / cancelled runs keep it. */
export const showAppLine = (d, upShown) => !(upShown && doneOk(d?.status));

/** current status line -> [i18n key, params]; null when nothing to show */
export function statusKey(d, now) {
  const st = d?.status;
  if (!st || !st.state) return d?.requested ? ['devices.upd.requested', {}] : null;
  if (isHelper(st)) return helperKey(st, now);
  if (st.stale && active(st)) return ['devices.upd.noResponse', {}];
  switch (st.state) {
    case 'requested':
      return ['devices.upd.requested', {}];
    case 'waiting':
      return ['devices.upd.waiting', {}];
    case 'permission':
      return ['devices.upd.permission', {}];
    case 'downloading':
      return Number.isFinite(st.pct) ? ['devices.upd.downloadingPct', { pct: st.pct }] : ['devices.upd.downloading', {}];
    case 'verifying':
      return ['devices.upd.verifying', {}];
    case 'awaiting-approval':
      return st.approved ? ['devices.upd.approvedGo', {}] : ['devices.upd.approval', {}];
    case 'cancelled':
      return ['devices.upd.cancelled', {}];
    case 'awaiting-confirm':
      return ['devices.upd.confirm', {}];
    case 'installing':
      return ['devices.upd.installing', {}];
    case 'installed':
      return st.target ? ['devices.upd.installedV', { v: String(st.target) }] : ['devices.upd.installed', {}];
    case 'failed':
      return st.detail ? ['devices.upd.failedWhy', { detail: String(st.detail) }] : ['devices.upd.failed', {}];
    default:
      return null;
  }
}

/** history entry -> [i18n key, params] */
export const histKey = (h) =>
  h?.result === 'installed'
    ? [h.via === 'helper-verified' ? 'devices.upd.h.histOk' : 'devices.upd.histOk', { v: String(h.target || '?') }]
    : h?.result === 'cancelled'
      ? ['devices.upd.histCancel', { v: String(h.target || '?') }]
      : ['devices.upd.histFail', { v: String(h?.target || '?'), detail: String(h?.detail || '?') }];

/** Update all line -> [i18n key, params]; null when no batch */
export function batchKey(b) {
  if (!b || !b.total) return null;
  const done = b.installed + b.failed + (b.cancelled || 0);
  if (b.active + b.stale > 0) return ['devices.upd.batchRun', { n: done, m: b.total, failed: b.failed }];
  return b.failed ? ['devices.upd.batchFail', { ok: b.installed, m: b.total, failed: b.failed }] : ['devices.upd.batchOk', { m: b.total }];
}

// 1.1-dev7: per-TV control, always visible in Settings > Devices (one TV at a time, independent of Update all).

/** the TV waits for Approve install in Zapp (approval on, not approved yet, the TV still answers or not) */
export const needsApproval = (d, mode = 'on') =>
  mode !== 'off' && active(d?.status) && d.status.state === 'awaiting-approval' && !d.status.approved;

/** devices waiting for Approve */
export const approvalCount = (list, mode = 'on') => (Array.isArray(list) ? list.filter((d) => needsApproval(d, mode)).length : 0);

/** the row's own control: {kind, v}
 *  run      an update is under way (progress + Cancel; Approve when it waits)
 *  update   a newer APK is stored: "Update to v"
 *  uptodate stored APK is not newer: greyed "Up to date"
 *  unknown  the TV never reported its app version (older than dev68 or not seen yet)
 *  nostore  no APK stored on the server: hint to check GitHub or upload */
export function rowCtl(d, stored) {
  if (pending(d)) return { kind: 'run', v: d.status?.target || d.available || '' };
  if (d?.available) return { kind: 'update', v: String(d.available) };
  if (!stored) return { kind: 'nostore', v: '' };
  if (!d?.app) return { kind: 'unknown', v: String(stored) };
  return { kind: 'uptodate', v: String(stored) };
}

// 1.1-dev8: the true state. The server cannot reach a TV: a TV's app version is only what it last reported
// (X-Zapp-App on its requests). An adb install kills the app and does not start it again, so the row may show the
// old version until Zapp TV runs. Show "last seen" and, when it matters, say the version is unconfirmed.
export const UNCONFIRMED_S = 600; // 10 min without contact

/** relative time of a unix ts (s) against now (s) -> [i18n key, params]; never / future = 'never' / 'now' */
export function agoKey(ts, now) {
  if (!Number.isFinite(ts) || ts <= 0) return ['devices.ago.never', {}];
  const s = Math.max(0, (Number.isFinite(now) ? now : Date.now() / 1000) - ts);
  if (s < 60) return ['devices.ago.now', {}];
  if (s < 3600) return ['devices.ago.min', { n: Math.floor(s / 60) }];
  if (s < 172800) return ['devices.ago.hour', { n: Math.floor(s / 3600) }];
  return ['devices.ago.day', { n: Math.floor(s / 86400) }];
}

/** the shown app version may be out of date: a newer APK is stored or an update is open, and the TV has not
 *  contacted Zapp for UNCONFIRMED_S (or never) */
export function unconfirmed(d, now) {
  if (!d || !(d.available || pending(d))) return false;
  const t = Number.isFinite(now) ? now : Date.now() / 1000;
  return !Number.isFinite(d.last_seen) || !d.last_seen || t - d.last_seen > UNCONFIRMED_S;
}

/** merge a GET /api/devices/updates answer into the rows: rows of devices the server no longer has are dropped;
 *  -> {list, fresh, helper} where fresh = the server has a device the list lacks (re-paired / new: load the full
 *  list). j = the whole answer (1.1-dev9: top-level helper, per row helper_tv) or just its devices array (helper
 *  then undefined: keep what you had). */
export function mergeUpdates(list, j) {
  const devs = Array.isArray(j) ? j : j?.devices;
  const by = new Map((Array.isArray(devs) ? devs : []).map((x) => [x.id, x]));
  const rows = Array.isArray(list) ? list : [];
  const out = rows.filter((x) => by.has(x.id)).map((x) => ({ ...x, ...by.get(x.id) }));
  const r = { list: out, fresh: out.length < by.size };
  if (j && !Array.isArray(j)) r.helper = j.helper ?? null;
  return r;
}

/** Upload error JSON / status -> [i18n key, params]; the server's own text wins when it sent one */
export function uploadErr(status, body) {
  if (body && typeof body.error === 'string' && body.error) return ['tvapp.errServer', { error: body.error }];
  if (status === 413) return ['tvapp.errBig', {}];
  if (status === 409) return ['tvapp.errOlder', {}];
  if (status === 403) return ['tvapp.errAdmin', {}];
  return ['common.failedHttp', { status }];
}

// 1.1-dev5: TV app from GitHub Releases (Settings > TV app "Get new versions"), server side in tvfetch.py.
export const AUTO_MODES = ['off', 'fetch', 'update'];
export const APPROVE_MODES = ['on', 'off']; // 1.1-dev7 Settings tvAppApprove
export const REPO_RE = /^[A-Za-z0-9][A-Za-z0-9-]{0,38}\/[A-Za-z0-9_.-]{1,100}$/;

/** owner/name of a github.com repo (same rule as the server) */
export const okRepo = (v) => {
  const s = String(v ?? '').trim();
  return REPO_RE.test(s) && s.split('/')[1].replace(/\./g, '') !== '';
};

/** last GitHub check {at, ok, version, error, stored} -> [i18n key, params]; null when never checked */
export function lastKey(l) {
  if (!l || !l.at) return null;
  if (!l.ok) return ['tvapp.auto.lastFail', { error: String(l.error || '?') }];
  if (l.stored) return ['tvapp.auto.lastStored', { v: String(l.version || '') }];
  return ['tvapp.auto.lastOk', { v: String(l.version || '') }];
}
