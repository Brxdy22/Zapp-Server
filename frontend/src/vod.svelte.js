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

// Played marks (GET /api/vod/played: Zapp positions + AerioTV progress, read-only):
// m / e: id -> [share watched (1 = finished), updated unix s, series id (episodes)].
// One small cached answer, replaced whole ($state.raw): cards read a plain property.
class Played {
  d = $state.raw({ m: {}, e: {} });
}
export const PL = new Played();
let plAt = 0;
let plBusy = false;
export function loadPlayed(force = false) {
  if (plBusy || (!force && Date.now() - plAt < 3000)) return;
  plBusy = true;
  plAt = Date.now();
  fetch('/api/vod/played')
    .then((r) => (r.ok ? r.json() : null))
    .then((d) => d && (PL.d = d))
    .catch(() => {})
    .finally(() => (plBusy = false));
}
const playedEp = (sid) => {
  let best = null;
  for (const id in PL.d.e) {
    const v = PL.d.e[id];
    if (v[2] === sid && (!best || v[1] > best.t)) best = { e: +id, done: v[0] >= 1, t: v[1] };
  }
  return best;
};

// Last episode started per series (Play on the series page picks up there):
// this browser's pick or the played marks (other devices too), whichever is newer
export function lastEp(sid) {
  let own = null;
  try {
    own = JSON.parse(localStorage.getItem(`zapp.lastep.${sid}`) || 'null');
  } catch {}
  const pl = playedEp(sid);
  return pl && (!own || pl.t > (own.t || 0)) ? pl : own;
}
export function setLastEp(sid, e, done = false) {
  try {
    localStorage.setItem(`zapp.lastep.${sid}`, JSON.stringify({ e, done, t: Math.floor(Date.now() / 1000) }));
  } catch {}
}
