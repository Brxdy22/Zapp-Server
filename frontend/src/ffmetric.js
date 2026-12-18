// 1.2.1-dev1 (Phase 3+4 item 4): first-frame metric. Once per open, the TV app's page tells the server how long the
// first picture took: POST /api/device/metric {eng, kind, ff, cls, zap?} (backend tvmetric.py: device token only,
// <= 512 B, memory ring per TV, p50 / p90 on the Devices page). Callers: nativeplay.js (first app `stats` with
// ff >= 0: the app's own open -> first frame ms, APK 1.5 adds `zap`), VodPlayer.svelte / player.svelte.js (web engine
// first 'playing': ms from the start of the play, so web numbers include the page's own probe / setup).
// Paired TV only (tvcfg.js tvDev.on), fire-and-forget on idle (never awaited, errors ignored: playback never waits),
// at most one POST per GAP ms (a zap burst sends the first one). Pure body check (ffmetric.test.js).
import { tvDev } from './tvcfg.js';

export const URL = '/api/device/metric';
export const GAP = 2000;
export const FF_MAX = 120000; // ms, as the server
const ZK = ['pl', 'seg', 'vinit', 'ready'];
const ms = (v, lo = 0) => Number.isInteger(v) && v >= lo && v <= FF_MAX;

/** A report -> the POST body (only the fields the server takes, numbers rounded) or null when not sendable. */
export function bodyOf({ eng, kind, ff, cls = '', zap } = {}) {
  if ((eng !== 'native' && eng !== 'web') || (kind !== 'live' && kind !== 'vod')) return null;
  const f = Math.round(+ff);
  if (!ms(f)) return null;
  const b = { eng, kind, ff: f, cls: cls === 'hi' || cls === 'lo' ? cls : '' };
  if (zap && typeof zap === 'object') {
    const z = {};
    if (typeof zap.keep === 'boolean') z.keep = zap.keep;
    for (const k of ZK) {
      const v = Math.round(+zap[k]);
      if (ms(v, -1)) z[k] = v;
    }
    if (Object.keys(z).length) b.zap = z;
  }
  return b;
}

let last = -Infinity;
/** Devices page: ms -> seconds text with one decimal ('' when not a number). */
export const secs = (v) => (Number.isFinite(v) ? (v / 1000).toFixed(1) : '');

/** Test aid: forget the throttle. */
export const ffReset = () => void (last = -Infinity);

/** Post report m (bodyOf) once: paired TV only, one per GAP ms, on idle. true = queued. Never throws. */
export function ffSend(m, { device = tvDev.on, f = globalThis.fetch, now = Date.now(), idle } = {}) {
  if (!device || typeof f !== 'function' || now - last < GAP) return false;
  const b = bodyOf(m);
  if (!b) return false;
  last = now;
  const run = idle || globalThis.requestIdleCallback || ((fn) => setTimeout(fn, 0));
  try {
    run(
      () => {
        try {
          const p = f(URL, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(b), keepalive: true });
          p?.catch?.(() => {});
        } catch {}
      },
      { timeout: 5000 },
    );
  } catch {
    return false;
  }
  return true;
}
