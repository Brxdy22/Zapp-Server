// Live subtitles / captions (dev54 rule): OFF at every channel start, on every profile, whatever the
// Settings subtitle pref says (that pref is for movies and series) and whatever the stream carries
// (CEA-608/708 captions). The viewer can turn them on in the player's track menu; that choice holds for
// this channel session only: it goes when the tile leaves the channel (zap or stop), a retry keeps it.
// Tiny, pure, no imports: part of the main bundle (player.svelte.js).

export const liveSubs = new Map(); // channel id -> picked text track index, or 'on' (captions asked for, tracks not there yet)

/** What to show on channel id: -1 off (the default), a track index, or 'on'. */
export const liveSubOf = (id, m = liveSubs) => (id != null && m.has(id) ? m.get(id) : -1);
/** Captions asked for on this channel: the player needs the hls.js build that reads them. */
export const liveCc = (id, m = liveSubs) => liveSubOf(id, m) !== -1;
/** Viewer pick in the track menu: -1 / null = off (back to the default), else a track index or 'on'. */
export function setLiveSub(id, k, m = liveSubs) {
  if (id == null) return;
  if (k == null || k === -1) m.delete(id);
  else m.set(id, k);
}
/** The channel session ended (zap away or stop): its pick goes. */
export const endLiveSub = (id, m = liveSubs) => id != null && m.delete(id);
