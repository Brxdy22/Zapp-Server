// Title page trailer gate (dev82): the only trailer code in the Title chunk (the rest is in trailer.js, loaded
// with the lazy Trailer chunk when one starts).
const ID = /^[A-Za-z0-9_-]{11}$/;
export const okId = (id) => typeof id === 'string' && ID.test(id);

/** Autoplay allowed now? o: { id, on (setting for this device), kid, saveData, vod (V.id set),
 *  live (live player audibly playing), hidden (tab), stopped (Play / user stop / error on this page visit) }.
 *  dev89: reduced motion no longer blocks it (the per-device Trailers setting decides; web default on). */
export function gate(o) {
  return !!(o && okId(o.id) && ready(o));
}
/** gate() without the id: may the trailer autoplay now (id aside)? */
export function ready(o) {
  return !!(o && o.on && !o.kid && !o.saveData && !o.vod && !o.live && !o.hidden && !o.stopped);
}
/** dev89: may a title without a stored id ask TMDB for one (dev83 fallback)? Trailers on for this device, not a
 *  kid. Not tied to the autoplay state: a live tile or VOD playing must not leave the title without a trailer
 *  (movies have far fewer stored ids than series, so they lost the Trailer button and the autoplay). */
export function lookOk(o) {
  return !!(o && o.on && !o.kid && !o.saveData && !o.hidden);
}
/** Trailer button (with sound, user asked) allowed now: kid profiles never, never over a playing title. dev137: a
 *  playing live tile no longer hides it (a background music channel left no trailer at all): the press pauses
 *  the tile first (Title.svelte trLiveOff). Autoplay still waits while any live tile plays,
 *  muted or not (dev138 user rule; gate()). */
export const manualOk = (o) => !!(o && okId(o.id) && !o.kid && !o.vod && !o.hidden);

// dev92: a trailer in the hero owns the play / pause keys (Space / k, TV remote Play / Pause) while it is on the
// page: the global player keys (Player.svelte) ask here first, so a paused live tile stays paused and the trailer
// is not ended. One plain slot (no state, no per-render work): Trailer.svelte sets it on mount, clears it on unmount.
// The live player's own buttons (SeekBar / TvBar) still act on live: an explicit live action ends the trailer.
export const TRK = { toggle: null, paused: () => false };
/** Player key -> true when a hero trailer took it. want: 'toggle' (Space / k / remote Play-Pause), 'play' or
 *  'pause' (remote keys: already in that state = used up, no change) */
export function trailerKey(want = 'toggle') {
  if (!TRK.toggle) return false;
  if (want === 'toggle' || (want === 'play') === TRK.paused()) TRK.toggle();
  return true;
}
