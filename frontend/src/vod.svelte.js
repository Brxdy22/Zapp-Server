import { sfx } from './profiles.svelte.js';
import { warmKeep } from './warm.js';
export { refetchPages, mergePages } from './pages.js'; // main bundle: Movies + Shelf share it (dev77)
// VOD player state shared by App, the title pages and the (lazy) player.
// id + kind ('movie' | 'episode'): title playing (full page on its
// #/vod/<kind>/<id>/play route, else the floating mini player); back: the
// play route was pushed by us, so Collapse can go back in history instead of
// adding an entry.
export const V = $state({ id: null, kind: 'movie', back: false });

// VOD index generation (dev76, server dwatch status "vod"): n bumps when a movie / series index build finished
// (lists, rows and title pages refetch: ids Dispatcharr dropped vanish), mv when a build moved saved marks to new
// ids (Watch later, liked, played marks, Continue watching reload). Fed by data.svelte.js from the status poll it
// makes anyway: no request of its own.
export const VG = $state({ n: 0, mv: 0 });

// Grid card data by 'movie:<id>' / 'series:<id>': the title page renders it
// at once while the details request runs.
export const seed = new Map();

// Previous hash (set by App): in-app Back buttons use history.back() only
// when it stays inside the VOD pages.
export const nav = { prev: '' };

// "Play from start" request: the player started for (or already playing) key '<kind>:<id>' skips
// its saved spot (no resume / seeks to 0). n bumps per request so a mounted player sees repeats.
export const FS = $state({ key: '', n: 0 });

// Source picked on a title page while that title plays: the player switches (it stops the old stream
// first, then posts the pick). key '<kind>:<id>', acct = account id or null (Auto), n bumps per request,
// done(error?) is called by the player once the pick is in.
export const SRC = $state({ key: '', acct: null, n: 0, done: null });

export const playHash = (kind, id) => `#/vod/${kind}/${id}/play`;
// Plain play resumes an in-progress title (the player reads /info resume); fromStart starts at 0
export function play(kind, id, fromStart = false) {
  warmKeep(kind, id); // dev136: a title page pre-warm of this title runs on (the player's /info joins it)
  if (fromStart) {
    FS.key = `${kind}:${id}`;
    FS.n++;
  }
  V.back = true;
  location.hash = playHash(kind, id);
}
export function back(fallback = '#/movies') {
  if (/^#\/(movies|series|vod|myzapp|dashboard|live|collection)\b/.test(nav.prev)) history.back();
  else location.hash = fallback;
}

// Played marks (GET /api/vod/played: Zapp positions + AerioTV progress, read-only):
// m: id -> [share watched (1 = finished), updated unix s, resume spot s (0 = none)];
// e: id -> [share, updated, series id, resume spot].
// One small cached answer, replaced whole ($state.raw): cards read a plain property.
class Played {
  d = $state.raw({ m: {}, e: {} });
  ok = $state(false); // true once an answer landed (collection tiles then trust these marks over the server's)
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
    .then((d) => d && ((PL.d = d), (PL.ok = true)))
    .catch(() => {})
    .finally(() => (plBusy = false));
}
const playedEp = (sid) => {
  let best = null;
  for (const id in PL.d.e) {
    const v = PL.d.e[id];
    // no resume spot: finished or past the near-end mark (counts as done, Play moves on)
    if (v[2] === sid && (!best || v[1] > best.t)) best = { e: +id, done: v[0] >= 1 || !v[3], t: v[1], at: v[3] || 0 };
  }
  return best;
};

// Last episode started per series (Play on the series page picks up there):
// this browser's pick or the played marks (other devices too), whichever is newer
export function lastEp(sid) {
  let own = null;
  try {
    own = JSON.parse(localStorage.getItem(`zapp.lastep${sfx}.${sid}`) || 'null');
  } catch {}
  const pl = playedEp(sid);
  return pl && (!own || pl.t > (own.t || 0)) ? pl : own;
}
export function setLastEp(sid, e, done = false) {
  try {
    localStorage.setItem(`zapp.lastep${sfx}.${sid}`, JSON.stringify({ e, done, t: Math.floor(Date.now() / 1000) }));
  } catch {}
}

// Resume spot (s) of an in-progress movie / episode from the played marks, else 0
export const resumeAt = (kind, id) => (kind === 'movie' ? PL.d.m[id]?.[2] : PL.d.e[id]?.[3]) || 0;
// 41:20 / 1:02:05
export function clock(s) {
  s = Math.max(0, Math.floor(s || 0));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const x = String(s % 60).padStart(2, '0');
  return h ? `${h}:${String(m).padStart(2, '0')}:${x}` : `${m}:${x}`;
}
