// 1.1.4-dev1 TV barebones: server-pushed TV config (GET /api/device/me "tv_config"; admins edit it in web Settings >
// TVs and updates: an all-TVs default plus a per-TV override). Main bundle, tiny, pure helpers tested in tvcfg114.test.js.
// TV app only (device token, session.js who.device): the last answer is kept in localStorage zapp.tvcfg and used at
// once on the next start; ONE GET per page load, on idle after the first paint. No polling. A web browser runs nothing.
//
// What the web layer applies today: engine 'web' = the web player on this TV (native never starts). engine 'native' =
// the TV app's Media3 player while the app allows it (its own Web / Native choice and 3-failures-in-24 h auto-off
// still win); any native failure falls back to the web player for that title (VodPlayer toWeb, live NWEB).
// passthrough / afr: carried for the APK (Phase 3/4: open.pt / open.afr); the app's local settings rule today.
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

/** Server says: web player on this TV. */
export const srvWeb = (c = tvc) => c.engine === 'web';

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
  Object.assign(tvc, cfgOf(lsGet()));
  const idle = globalThis.requestIdleCallback || ((fn) => setTimeout(fn, 300));
  idle(
    () =>
      f('/api/device/me', { cache: 'no-store' })
        .then((r) => (r.ok ? r.json() : null))
        .then((d) => {
          if (!d || !d.tv_config) return;
          const c = cfgOf(d.tv_config);
          Object.assign(tvc, c);
          lsSet(c);
        })
        .catch(() => {}),
    { timeout: 3000 },
  );
}
