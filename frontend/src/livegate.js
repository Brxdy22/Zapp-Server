// dev125: may a live tile play on the TV app's native Media3 player (APK 0.9.0 = ZappApp.npVer() 7)? Pure (livenative125.test.js). Main bundle (player.svelte.js), tiny: a
// web browser stops at the first compare (tv false) and never loads livenative.js.
import { srvWeb, tvc } from './tvcfg.js';
import { BEHIND, liveTarget } from './liveseek.js';

/** The app plays live natively: np bridge, its Native setting on (asked at each start), bridge version 7+, and
 * (1.1.4-dev1) the server's TV config does not say engine 'web' for this TV (tvcfg.js). */
export function npLive(app, c = tvc) {
  try {
    return typeof app?.np === 'function' && !srvWeb(c) && app.npEnabled() === true && app.npVer?.() >= 7;
  } catch {
    return false;
  }
}

/** dev143: bridge version whose `rect` really moves / resizes the app's picture (APK native mini player): leaving
 * full screen keeps native playing in the dock / mini card box instead of a cold hls.js start at the live point. */
export const NP_RECT = 9;
export function rectLive(app) {
  try {
    return app?.npVer?.() >= NP_RECT;
  } catch {
    return false;
  }
}

/** tv, full screen, tile i is the sound tile and the only one with a channel, captions off (they need hls.js),
 * channel not moved to the web player this session (web), bridge ok. dev143: keep = the tile plays natively now:
 * out of full screen it stays native when the app can draw into a box (npVer NP_RECT; older apps: web). */
export const natOk = ({ tv, full, i, active, tiles, cc, web, app, keep = false }) =>
  !!tv && (!!full || (!!keep && rectLive(app))) && i === active && tiles.every((t, k) => k === i || !t.ch) && !cc && !web && npLive(app);

/** dev142: what natSync does for the sound tile. want = natOk now, nv = it plays natively now.
 * 'native': start the app's player now; 'web': the app stops now, hls.js starts after the next paint
 * (Back from full screen: the guide shows at once, the dock start screen covers the cold start); null: as is. */
export const engineStep = (want, nv) => (!!want === !!nv ? null : want ? 'native' : 'web');

/** dev142: fn after the next frame was painted (a rAF, then a task): heavy starts never hold the frame a key
 * changed. raf / later injectable (tests). */
export function afterPaint(fn, raf = globalThis.requestAnimationFrame, later = setTimeout) {
  if (typeof raf !== 'function') return later(fn, 0);
  raf(() => later(fn, 0));
}

/** dev143: older app (no rect): Back out of full screen hands native over to hls.js. A rewound native spot
 * (st = livenative.js state(): {start, live, cur, dvr}) goes along as seconds behind the live point for channel id;
 * null = at / near live (hls.js starts at its live point as before). */
export function natBack(st, id) {
  if (!st || !(st.live > st.start)) return null;
  const s = st.live - st.cur;
  return st.dvr && s > BEHIND ? { id, s } : null;
}

/** dev143: hls.js start for a handoff s seconds behind live: d = its first live playlist details (fragmentStart,
 * edge), sync = its live distance (s). Inside the window (liveseek.js EDGE_PAD); null = near live (default start). */
export function backStart(d, sync, s) {
  const start = Number.isFinite(d?.fragmentStart) ? d.fragmentStart : d?.fragments?.[0]?.start;
  const edge = d?.edge;
  if (!Number.isFinite(start) || !Number.isFinite(edge) || !(s > 0)) return null;
  const live = Math.max(start, edge - sync);
  if (!(live > start)) return null;
  return liveTarget(live - s, start, live);
}
