// dev141: TV launcher cards open zapp://live/<ch>/full -> web #/live/<ch>/full (App.svelte route): the channel id, or
// null for any other hash (#/live/<ch> keeps its old meaning: the guide on that channel).
const FULL = /^#\/?live\/(\d{1,9})\/full\/?$/;

export function liveFull(hash) {
  const m = FULL.exec(String(hash || '').split('?')[0]);
  const id = m ? Number(m[1]) : 0;
  return id > 0 ? id : null;
}

// dev142: Back out of a full screen the /full route opened. from = the hash before that route (App.svelte).
// 'home': TV Home (it stops live): one history step, nothing restarts on the way (no guide paint, no web start);
// 'back': another page: leave full screen, then one history step (live goes on in the side spot);
// 'guide': a live route or unknown (the guide was under it anyway): leave full screen onto the guide.
export function fullBack(from) {
  const h = String(from || '');
  if (!h) return 'guide';
  const page = h.replace(/^#\/?/, '').split(/[/?]/)[0];
  if (page === 'live') return 'guide';
  return page === '' || page === 'dashboard' ? 'home' : 'back';
}

/** dev142: TV mini player caption: the programme of list ([{t, s, e}] ms, LNOW) airing at t -> {t: title, f: 0..1
 * elapsed}, null when none (gap, ended, unknown). */
export function nowOf(list, t) {
  for (const p of list || []) if (p.s <= t && t < p.e) return { t: p.t || '', f: Math.min(1, Math.max(0, (t - p.s) / (p.e - p.s))) };
  return null;
}

/** 1.2.0.1: the TV mini card needs a programme read (GET /api/live/<id>/now) for channel id at t (ms): LNOW
 * ({id, list}) is another channel's or ran out (nothing airing now), and the last ask for this channel ({id, at})
 * was not within NOW_RETRY ms. Guide data kept by the Live page (LNOW) is used as is. */
export const NOW_RETRY = 60000;
export function nowNeed(lnow, id, t, ask) {
  if (id == null) return false;
  if (lnow?.id === id && nowOf(lnow.list, t)) return false;
  return !(ask && ask.id === id && t - ask.at < NOW_RETRY);
}
/** GET /api/live/<id>/now answer ({l: [{t, s, e}]}, epoch s) -> LNOW list ([{t, s, e}] ms). */
export const nowList = (j) =>
  (Array.isArray(j?.l) ? j.l : []).filter((p) => p && p.e > p.s).map((p) => ({ t: p.t || '', s: p.s * 1000, e: p.e * 1000 }));

/** dev144: a short OK (tvok keyup / Enter) on the TV live box. Out of full screen (Live page dock, mini card on other
 * pages, multiview too) = 'full' (no control bar on the box, the native picture just takes the full rect); in full
 * screen or with focus on the bar = 'pass' (the full-screen OK: channel list / bar button / multiview grid). */
export function boxOk({ full = false, onBar = false } = {}) {
  return full || onBar ? 'pass' : 'full';
}
