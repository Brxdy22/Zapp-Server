// Title page trailer gate (dev82): the only trailer code in the Title chunk (the rest is in trailer.js, loaded
// with the lazy Trailer chunk when one starts).
const ID = /^[A-Za-z0-9_-]{11}$/;
export const okId = (id) => typeof id === 'string' && ID.test(id);

/** Autoplay allowed now? o: { id, on (setting for this device), kid, reduced, saveData, vod (V.id set),
 *  live (live player playing), hidden (tab), stopped (Play / user stop / error on this page visit) } */
export function gate(o) {
  return !!(o && okId(o.id) && ready(o));
}
/** gate() without the id: may a trailer id be looked up now (dev83 TMDB fallback)? */
export function ready(o) {
  return !!(o && o.on && !o.kid && !o.reduced && !o.saveData && !o.vod && !o.live && !o.hidden && !o.stopped);
}
/** Trailer button (with sound, user asked) allowed now: kid profiles never, never over a playing title */
export const manualOk = (o) => !!(o && okId(o.id) && !o.kid && !o.vod && !o.live && !o.hidden);

