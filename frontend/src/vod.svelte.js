// VOD player state shared by App, the title pages and the (lazy) player.
// id + kind ('movie' | 'episode'): title playing (full page on its
// #/vod/<kind>/<id>/play route, else the floating mini player); back: the
// play route was pushed by us, so Collapse can go back in history instead of
// adding an entry.
export const V = $state({ id: null, kind: 'movie', back: false });

// Grid card data by 'movie:<id>' / 'series:<id>': the title page renders it
// at once while the details request runs.
export const seed = new Map();

// Previous hash (set by App): in-app Back buttons use history.back() only
// when it stays inside the VOD pages.
export const nav = { prev: '' };

export const playHash = (kind, id) => `#/vod/${kind}/${id}/play`;
export function play(kind, id) {
  V.back = true;
  location.hash = playHash(kind, id);
}
export function back(fallback = '#/movies') {
  if (/^#\/(movies|series|vod)\b/.test(nav.prev)) history.back();
  else location.hash = fallback;
}

// Last episode started per series (Play on the series page picks up there)
export function lastEp(sid) {
  try {
    return JSON.parse(localStorage.getItem(`zapp.lastep.${sid}`) || 'null');
  } catch {
    return null;
  }
}
export function setLastEp(sid, e, done = false) {
  try {
    localStorage.setItem(`zapp.lastep.${sid}`, JSON.stringify({ e, done }));
  } catch {}
}
