// TV app updates (1.1-dev4), pure helpers (tested in tvapp.test.js): upload form checks for Settings > TV app
// (TvAppSettings.svelte) and the per-device update status line in Settings > Devices (Devices.svelte).

export const VER_RE = /^\d{1,4}(\.\d{1,4}){1,3}$/;
export const MAX_APK = 80 * 1024 * 1024; // server limit (413 above it)

/** versionName like 1.1 or 1.1.1 (the TV compares it with its own). */
export const okVersion = (v) => VER_RE.test(String(v ?? '').trim());

/** versionCode: a positive whole number (Android int). Returns the number or null. */
export function okCode(v) {
  const s = String(v ?? '').trim();
  if (!/^\d{1,10}$/.test(s)) return null;
  const n = Number(s);
  return n >= 1 && n <= 2147483647 ? n : null;
}

/** A picked file looks like an APK (name + size); the server checks the bytes. */
export const okApk = (f) => !!f && /\.apk$/i.test(f.name || '') && f.size > 0 && f.size <= MAX_APK;

/** bytes -> "12.3 MB" (one decimal, MB = 1024²). */
export const fmtSize = (b) => (Number.isFinite(b) && b >= 0 ? `${(b / 1048576).toFixed(1)} MB` : '');

/** first 12 hex chars of a sha256 */
export const shortSha = (s) => (typeof s === 'string' ? s.slice(0, 12) : '');

const BUSY = ['downloading', 'verifying', 'awaiting-confirm'];

/** a device still on its way (update asked, or the TV reports a non-final step): Devices polls only then */
export const pending = (d) => !!d && ((d.requested && !d.status) || BUSY.includes(d.status?.state));
export const anyPending = (list) => Array.isArray(list) && list.some(pending);

/** poll delay: 5 s for the first 2 minutes, then 30 s (a TV that is off never answers) */
export const pollDelay = (n) => (n < 24 ? 5000 : 30000);

/** device status -> [i18n key, params] for the Devices row; null when nothing to show */
export function statusKey(d) {
  const st = d?.status;
  if (!st || !st.state) return d?.requested ? ['devices.upd.requested', {}] : null;
  switch (st.state) {
    case 'downloading':
      return Number.isFinite(st.pct) ? ['devices.upd.downloadingPct', { pct: st.pct }] : ['devices.upd.downloading', {}];
    case 'verifying':
      return ['devices.upd.verifying', {}];
    case 'awaiting-confirm':
      return ['devices.upd.confirm', {}];
    case 'installed':
      return ['devices.upd.installed', {}];
    case 'failed':
      return st.detail ? ['devices.upd.failedWhy', { detail: String(st.detail) }] : ['devices.upd.failed', {}];
    default:
      return null;
  }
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
