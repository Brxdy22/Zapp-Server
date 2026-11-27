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
/** Trailer button (with sound, user asked) allowed now: kid profiles never, never over a playing title */
export const manualOk = (o) => !!(o && okId(o.id) && !o.kid && !o.vod && !o.live && !o.hidden);
