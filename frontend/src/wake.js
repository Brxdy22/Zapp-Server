// Back from a long hidden spell (TV sleep / screen off: the APK pauses the WebView; a background tab): what a live
// tile needs. Pure (wake.test.js); player.svelte.js runs it on visibilitychange.
export const WAKE_MS = 30000; // shorter spells: nothing to check

/**
 * away: ms hidden; paused: the video is paused now; pausedAt: when it paused (0 = never); hiddenAt: when the page hid.
 * 'none': short spell, or a pause the user made before leaving (kept). 'restart': paused while away (the system did
 * it, the server dropped the idle channel since): fresh start. 'check': it says it plays: restart if it does not
 * move within a few seconds (stale decoder / dead connection after sleep). gone: a native tile the app stopped.
 */
export function wakeAct(away, paused, pausedAt, hiddenAt, min = WAKE_MS, gone = false) {
  // dev129: the TV app stopped native play while hidden (sleep / Home: onStop releases the player): restart at any
  // spell length (a 20 s sleep left live paused). A pause made before leaving (pausedAt < hiddenAt) stays.
  if (gone && paused && hiddenAt > 0) return pausedAt >= hiddenAt ? 'restart' : 'none';
  if (!(away >= min)) return 'none';
  if (paused) return pausedAt >= hiddenAt ? 'restart' : 'none';
  return 'check';
}

// Background audio watch (hidden tab, the sound tile playing live): Chrome throttles a hidden page's timers to once
// a minute after a few silent minutes, so a live stall there never recovers (hls.js runs on timers: playlist once a
// minute, no segments). A tiny Worker ticks (worker timers are not throttled) and this rule decides per tick.
export const BG_TICK = 2000; // ms between worker ticks
export const BG_STUCK = 8000; // no progress this long while meant to play: rebuild the player
export const BG_GAP = 30000; // at most one rebuild per this long (the server cool-down ends a hopeless loop)

/**
 * st: { moved, movedAt, fix } per tile (mutated). on: tile is meant to play (sound tile, not paused, no error).
 * 'rebuild' when currentTime has not moved for BG_STUCK and the last rebuild is BG_GAP ago, else 'none'.
 */
export function bgAct(st, now, cur, on) {
  if (!on) return (st.movedAt = 0), 'none';
  if (!st.movedAt || cur !== st.moved) return (st.moved = cur), (st.movedAt = now), 'none';
  if (now - st.movedAt < BG_STUCK || now - (st.fix || 0) < BG_GAP) return 'none';
  st.fix = now;
  st.movedAt = 0;
  return 'rebuild';
}
