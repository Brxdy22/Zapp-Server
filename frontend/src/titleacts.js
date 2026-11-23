// Long press (TV: hold OK) / right-click menu of any title or channel link (#/vod/movie|series/<id>,
// #/live/<id>): one shared handler in App.svelte (event delegation, no per-card listeners) loads this chunk on
// first use. Items: Open details, Play / Resume, watched marks, out of Continue watching (only when in it),
// Watch later, Like; channels: Play, favourite. The menu is ActMenu (watch.svelte.js openActs).
import { t } from './i18n.svelte.js';
import { PL, loadPlayed, play, lastEp, resumeAt, clock } from './vod.svelte.js';
import { CW, markWatched, hideCont, isWatched, openActs } from './watch.svelte.js';
import { LT, loadLater, toggleLater } from './later.svelte.js';
import { LK, loadLiked, toggleLiked } from './liked.svelte.js';
import { isFav, toggleFav } from './data.svelte.js';
import { extItem } from './extplayer.js';

// Continue watching membership (server list, hidden ones left out): cached per CW change, 30 s at most
let cw = null,
  cwN = -1,
  cwAt = 0;
function contSet() {
  if (cw && cwN === CW.n && Date.now() - cwAt < 30000) return cw;
  cwN = CW.n;
  cwAt = Date.now();
  cw = fetch('/api/vod/continue')
    .then((r) => (r.ok ? r.json() : []))
    .then((d) => {
      const s = new Set();
      for (const c of Array.isArray(d) ? d : []) s.add(c.kind === 'movie' ? `movie:${c.id}` : c.sid ? `series:${c.sid}` : `episode:${c.id}`);
      return s;
    })
    .catch(() => {
      cwAt = 0; // next menu retries
      return null;
    });
  return cw;
}

// whole series: its episode ids from the details (only when that item is picked)
const seriesEps = (id) =>
  fetch(`/api/vod/series/${id}/details`)
    .then((r) => (r.ok ? r.json() : null))
    .then((d) => (d?.seasons || []).flatMap((s) => (s.eps || []).map((e) => ({ kind: 'episode', id: e.id, sid: d.id ?? id }))));

/** el: the focused / clicked link (menu anchor, focus comes back to it). kind 'movie' | 'series'. */
export async function openTitle(el, kind, id) {
  loadPlayed();
  const [inCw] = await Promise.all([contSet(), loadLater(), loadLiked()]);
  if (!el.isConnected) return;
  const series = kind === 'series';
  const href = `#/vod/${kind}/${id}`;
  const items = [{ label: t('watch.details'), run: () => (location.hash = href) }];
  if (!series) {
    const at = resumeAt('movie', id);
    items.push({ label: at ? t('title.resumeAt', { time: clock(at) }) : t('title.play'), run: () => play('movie', id) });
    items.push(...extItem(t, 'movie', id));
    const w = isWatched('movie', id);
    items.push({ label: t(w ? 'watch.markUnwatched' : 'watch.markWatched'), run: () => markWatched([{ kind: 'movie', id }], !w) });
  } else {
    // Resume the last episode started when it is not done (else the series page picks the next one)
    const l = lastEp(id);
    if (l && !l.done) items.push({ label: t('title.resume'), run: () => play('episode', l.e) });
    items.push({ label: t('watch.seriesWatched'), run: () => seriesEps(id).then((a) => markWatched(a, true)).catch(() => {}) });
    if (l || Object.values(PL.d.e).some((v) => v[2] === id))
      items.push({ label: t('watch.seriesUnwatched'), run: () => seriesEps(id).then((a) => markWatched(a, false)).catch(() => {}) });
  }
  // list not loaded (offline): a movie with a resume spot counts as in it
  if (inCw ? inCw.has(`${kind}:${id}`) : !series && resumeAt('movie', id) > 0) items.push({ label: t('watch.hide'), run: () => hideCont(kind, id) });
  items.push({ label: t(LT.has(kind, id) ? 'title.laterRemove' : 'title.laterSave'), run: () => toggleLater(kind, id) });
  items.push({ label: t(LK.has(kind, id) ? 'title.likeRemove' : 'title.likeAdd'), run: () => toggleLiked(kind, id) });
  openActs(el, items);
}

/** History row (My Zapp > History, hold OK / right-click): Open details, Play / Resume, watched mark,
 *  Remove from history. r: a /api/history row; on: { mark(watched), remove() } (the page updates itself). */
export function openHistory(el, r, on) {
  loadPlayed();
  const ep = r.kind === 'episode';
  const items = [];
  if (r.kind === 'movie' || r.sid) items.push({ label: t('watch.details'), run: () => (location.hash = r.kind === 'movie' ? `#/vod/movie/${r.id}` : `#/vod/series/${r.sid}`) });
  const at = resumeAt(r.kind, r.id);
  items.push({ label: at ? t('title.resumeAt', { time: clock(at) }) : t(ep ? 'hist.playEp' : 'title.play'), run: () => play(r.kind, r.id) });
  if (r.kind === 'movie' || ep) items.push(...extItem(t, r.kind, r.id));
  const w = r.f >= 1;
  items.push({ label: t(w ? 'watch.markUnwatched' : 'watch.markWatched'), run: () => on.mark(!w) });
  items.push({ label: t('hist.removeLong'), run: () => on.remove() });
  openActs(el, items);
}

/** Channel link (#/live/<id>): Play, favourite */
export function openChannel(el, id) {
  const on = isFav(id);
  openActs(el, [
    { label: t('guide.actPlay'), run: () => (location.hash = `#/live/${id}`) },
    { label: t(on ? 'guide.favOff' : 'guide.favOn'), run: () => toggleFav(id) },
  ]);
}
