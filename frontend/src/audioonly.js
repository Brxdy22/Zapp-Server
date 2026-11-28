// dev110 (F2): audio-only mode, pure parts (audioonly.test.js). The video is hidden (no picture paint) and a logo /
// poster card shows; the sound plays on. Bandwidth: only when the playlist has more than one level (an audio-only
// level, else the lowest bitrate). Zapp's own live / VOD playlists are single level today, so there it saves the
// paint work only (the decoder still gets the video).

/** The level to use in audio-only mode, or -1 (single level / none: nothing to switch). */
export function aoLevel(levels) {
  if (!Array.isArray(levels) || levels.length < 2) return -1;
  const audio = levels.findIndex((l) => l && !l.videoCodec && !!l.audioCodec && !l.width && !l.height);
  if (audio >= 0) return audio;
  let best = -1;
  levels.forEach((l, i) => {
    if (l && Number.isFinite(l.bitrate) && (best < 0 || l.bitrate < levels[best].bitrate)) best = i;
  });
  return best;
}

/** Audio only on / off for one hls.js instance -> what was done: 'level' (switched), 'auto' (back to auto), 'none'. */
export function aoApply(h, on) {
  if (!h) return 'none';
  const i = aoLevel(h.levels);
  if (i < 0) return 'none';
  if (on) {
    h.nextLevel = i; // at the next fragment, no buffer flush
    return 'level';
  }
  h.nextLevel = -1; // auto again
  return 'auto';
}

/** Share of a programme / title played (0..1), null when unknown. */
export function aoProgress(pos, dur) {
  if (!Number.isFinite(pos) || !Number.isFinite(dur) || dur <= 0) return null;
  return Math.max(0, Math.min(1, pos / dur));
}

/** Session flag from sessionStorage text ('1' = on). */
export const aoRead = (raw) => raw === '1';

/** Picture for the card: a URL as is, a VOD poster id -> its route, else null. */
export function aoImg(x) {
  if (typeof x === 'string' && (x.startsWith('/') || x.startsWith('http'))) return x;
  if (Number.isInteger(x) && x > 0) return `/api/vod/poster/${x}`;
  return null;
}
