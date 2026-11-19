// Remote keys for the players (pure, tested in vodkeys.test.js).
// Media keys arrive as keydown with e.key MediaPlayPause etc. (the TV app forwards KEYCODE_MEDIA_*; some
// remotes only set the DOM keyCode), mapped to one action name.
const BY_KEY = {
  MediaPlayPause: 'toggle',
  MediaPlay: 'play',
  MediaPause: 'pause',
  MediaFastForward: 'fwd',
  MediaRewind: 'back',
  MediaTrackNext: 'next',
};
const BY_CODE = { 179: 'toggle', 228: 'fwd', 227: 'back', 176: 'next' };

/** Media key action: 'toggle' | 'play' | 'pause' | 'fwd' | 'back' | 'next', else null. */
export function mediaAction(e) {
  return BY_KEY[e?.key] || ((!e?.key || e.key === 'Unidentified') && BY_CODE[e?.keyCode]) || null;
}

/** Seek direction of a held key: Left / Rewind -1, Right / FastForward +1, else 0. */
export function seekDir(e) {
  const a = BY_KEY[e?.key];
  if (e?.key === 'ArrowLeft' || a === 'back') return -1;
  if (e?.key === 'ArrowRight' || a === 'fwd') return 1;
  return 0;
}

/** Seconds a key held for ms moves past the first skip: 20 s/s for 2 s, then 60 s/s for 3 s, then 150 s/s. */
export function holdDist(ms) {
  const t = Math.max(0, ms || 0) / 1000;
  return 20 * Math.min(t, 2) + 60 * Math.min(Math.max(t - 2, 0), 3) + 150 * Math.max(t - 5, 0);
}

/** Target time of a hold: from base, dir, held ms, clamped to [0, total - 1]. */
export function holdTarget(base, dir, ms, total) {
  const end = isFinite(total) && total > 1 ? total - 1 : Infinity;
  return Math.max(0, Math.min(end, base + dir * holdDist(ms)));
}
