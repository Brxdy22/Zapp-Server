// Movie player state shared by App, the title pages and the (lazy) player.
// id: movie playing (full page on its #/vod/movie/<id>/play route, else the
// floating mini player); back: the play route was pushed by us, so Collapse
// can go back in history instead of adding an entry.
export const V = $state({ id: null, back: false });

// Grid card data by movie id: the title page renders it at once while the
// details request runs.
export const seed = new Map();

// Previous hash (set by App): in-app Back buttons use history.back() only
// when it stays inside the movie pages.
export const nav = { prev: '' };

export const playHash = (id) => `#/vod/movie/${id}/play`;
export function play(id) {
  V.back = true;
  location.hash = playHash(id);
}
export function back(fallback = '#/movies') {
  if (/^#\/(movies|vod)\b/.test(nav.prev)) history.back();
  else location.hash = fallback;
}
