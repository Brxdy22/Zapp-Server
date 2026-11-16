// Back from a long hidden spell (TV sleep / screen off: the APK pauses the WebView; a background tab): what a live
// tile needs. Pure (wake.test.js); player.svelte.js runs it on visibilitychange.
export const WAKE_MS = 30000; // shorter spells: nothing to check

/**
 * away: ms hidden; paused: the video is paused now; pausedAt: when it paused (0 = never); hiddenAt: when the page hid.
 * 'none': short spell, or a pause the user made before leaving (kept). 'restart': paused while away (the system did
 * it, the server dropped the idle channel since): fresh start. 'check': it says it plays: restart if it does not
 * move within a few seconds (stale decoder / dead connection after sleep).
 */
export function wakeAct(away, paused, pausedAt, hiddenAt, min = WAKE_MS) {
  if (!(away >= min)) return 'none';
  if (paused) return pausedAt >= hiddenAt ? 'restart' : 'none';
  return 'check';
}
