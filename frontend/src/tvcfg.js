// 1.1.4-dev1 TV barebones: server-pushed TV config (GET /api/device/me "tv_config"; admins edit it in web Settings >
// TVs and updates: an all-TVs default plus a per-TV override). Main bundle, tiny, pure helpers tested in tvcfg114.test.js.
// TV app only (device token, session.js who.device): the last answer is kept in localStorage zapp.tvcfg and used at
// once on the next start; ONE GET per page load, on idle after the first paint. No polling. A web browser runs nothing.
//
// What the web layer applies today: engine 'web' = the web player on this TV (native never starts). engine 'native' =
// the TV app's Media3 player while the app allows it (its own Web / Native choice and 3-failures-in-24 h auto-off
// still win); any native failure falls back to the web player for that title (VodPlayer toWeb, live NWEB).
// passthrough / afr: 1.2.1-dev1: sent in the native open as open.pt / open.afr to apps with npVer 10+ (APK 1.5:
// open > the app's /me cache > its local prefs), only once a real config is known (tvDev.src); older apps never get
// them (their local settings rule).
// ok_fullscreen: OK on a guide channel / Home live card plays it full screen at once (okFull; off = old two-step:
// first OK plays in the corner, second OK goes full).

export const KEY = 'zapp.tvcfg';
export const FIELDS = { engine: ['native', 'web'], passthrough: ['auto', 'off'], afr: ['vod', 'off', 'all'], ok_fullscreen: [true, false] };
export const DEF = Object.fromEntries(Object.entries(FIELDS).map(([k, v]) => [k, v[0]]));

/** Any value -> a full config: known keys with valid values, the rest from DEF. */
export function cfgOf(v) {
  const out = { ...DEF };
  if (v && typeof v === 'object' && !Array.isArray(v))
    for (const k in FIELDS) if (FIELDS[k].includes(v[k])) out[k] = v[k];
  return out;
}

/** Only the keys of c that differ from base (a per-TV override as the server stores it). */
export function diffOf(c, base) {
  const out = {};
  for (const k in FIELDS) if (c[k] !== undefined && c[k] !== base[k]) out[k] = c[k];
  return out;
}

/** This TV's config (DEF until the stored / fetched one is in). Plain object: nothing reactive, nothing polled. */
export const tvc = { ...DEF };

/** 1.2.1-dev1: on = this page runs on a paired TV (device token; ffmetric.js posts only then); src = tvc came from
 * the server (stored copy or fresh answer), not the built-in DEF (open.pt / open.afr only then). */
export const tvDev = { on: false, src: false };

/** Native open fields from the server config: {pt, afr} when on (nativeplay.js cfgNative(npVer): APK 1.5+), {} for
 * older apps or before a real config is known. */
export const ptAfr = (on, c = tvc, src = tvDev.src) => (on && src ? { pt: c.passthrough, afr: c.afr } : {});

/** Server says: web player on this TV. */
export const srvWeb = (c = tvc) => c.engine === 'web';

/** 1.2.1-dev1: a playable card took the focus (TvHome, after it settles): an npVer 10+ app (APK 1.5) builds its
 * player now (cmd warm, no media; the app itself skips it on low-memory TVs). Paired TV, server engine not web,
 * the app's Native switch on; at most once per WARM_MS. Older apps never get the command. Never throws. */
export const WARM_MS = 30000;
let warmAt = -Infinity;
export function npWarm(app = globalThis.window?.ZappApp, now = Date.now(), c = tvc) {
  if (!tvDev.on || srvWeb(c) || now - warmAt < WARM_MS || typeof app?.np !== 'function') return false;
  try {
    const v = app.npVer?.();
    if (!Number.isInteger(v) || v < 10 || app.npEnabled?.() !== true) return false;
    warmAt = now;
    app.np(JSON.stringify({ cmd: 'warm' }));
    return true;
  } catch {
    return false;
  }
}

/** OK on a channel = full screen at once. Only an explicit false turns it off (no config / no cache / server down = on). */
export const okFull = (c = tvc) => c?.ok_fullscreen !== false;

function lsGet() {
  try {
    return JSON.parse(localStorage.getItem(KEY) || 'null');
  } catch {
    return null;
  }
}
function lsSet(c) {
  try {
    localStorage.setItem(KEY, JSON.stringify(c));
  } catch {}
}

/** main.js, before the first mount: device token only. Stored copy now, fresh one on idle. */
export function startTvCfg(device, f = globalThis.fetch) {
  if (!device) return;
  tvDev.on = true;
  const ls = lsGet();
  if (ls) tvDev.src = true;
  Object.assign(tvc, cfgOf(ls));
  const idle = globalThis.requestIdleCallback || ((fn) => setTimeout(fn, 300));
  idle(
    () =>
      f('/api/device/me', { cache: 'no-store' })
        .then((r) => (r.ok ? r.json() : null))
        .then((d) => {
          if (!d || !d.tv_config) return;
          const c = cfgOf(d.tv_config);
          Object.assign(tvc, c);
          tvDev.src = true;
          lsSet(c);
        })
        .catch(() => {}),
    { timeout: 3000 },
  );
}
