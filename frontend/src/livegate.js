// dev125 (F9 S9): may a live tile play on the TV app's native Media3 player (APK 0.9.0 = ZappApp.npVer() 7, wiki
// zapp-f9-media3-plan "S9 bridge contract")? Pure (livenative125.test.js). Main bundle (player.svelte.js), tiny: a
// web browser stops at the first compare (tv false) and never loads livenative.js.

/** The app plays live natively: np bridge, its Native setting on (asked at each start), bridge version 7+. */
export function npLive(app) {
  try {
    return typeof app?.np === 'function' && app.npEnabled() === true && app.npVer?.() >= 7;
  } catch {
    return false;
  }
}

/** tv, full screen, tile i is the sound tile and the only one with a channel, captions off (they need hls.js),
 * channel not moved to the web player this session (web), bridge ok. */
export const natOk = ({ tv, full, i, active, tiles, cc, web, app }) =>
  !!tv && !!full && i === active && tiles.every((t, k) => k === i || !t.ch) && !cc && !web && npLive(app);
