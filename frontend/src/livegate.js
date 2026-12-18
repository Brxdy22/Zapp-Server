// dev125: may a live tile play on the TV app's native Media3 player (APK 0.9.0 = ZappApp.npVer() 7)? Pure (livenative125.test.js). Main bundle (player.svelte.js), tiny: a
// web browser stops at the first compare (tv false) and never loads livenative.js.
import { srvWeb, tvc } from './tvcfg.js';

/** The app plays live natively: np bridge, its Native setting on (asked at each start), bridge version 7+, and
 * (1.1.4-dev1) the server's TV config does not say engine 'web' for this TV (tvcfg.js). */
export function npLive(app, c = tvc) {
  try {
    return typeof app?.np === 'function' && !srvWeb(c) && app.npEnabled() === true && app.npVer?.() >= 7;
  } catch {
    return false;
  }
}

/** tv, full screen, tile i is the sound tile and the only one with a channel, captions off (they need hls.js),
 * channel not moved to the web player this session (web), bridge ok. */
export const natOk = ({ tv, full, i, active, tiles, cc, web, app }) =>
  !!tv && !!full && i === active && tiles.every((t, k) => k === i || !t.ch) && !cc && !web && npLive(app);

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
