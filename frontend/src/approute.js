// Phase 2: App.svelte route parse + rail list, pure (no DOM, no runes): approute.test.js.
// Routes: #/live[/<ch>[/full]], #/movies[?filters], #/series[?filters], #/vod/movie/<id>[/play],
// #/vod/series/<id>, #/vod/episode/<id>/play, #/vod/rec/<id>/play, #/recordings, #/vod/person/<tmdb id>,
// #/collection/<key>[?n=<name>], #/dashboard[/server|/svc/<name>[/all/<new|pop>]], #/myzapp[/<row>], #/pair?code=
// Every parse returns { r: route, to: hash to put in place first (history.replaceState) or null }.
import { collRoute } from './coll.js';
import { liveFull } from './livefull.js';

// Rail pages (App.svelte NAV ids). TV rail: Home (the dashboard route), Live, Movies, Series, Settings, and
// Recordings only once a recording exists. #/myzapp stays routable on TV, it just has no rail item.
export const PAGES = ['dashboard', 'live', 'movies', 'series', 'myzapp', 'recordings', 'settings'];
export const TV_RAIL = ['dashboard', 'live', 'movies', 'series', 'recordings', 'settings'];

export function parseRoute(hash, tv = false) {
  const h = String(hash || '');
  const [page = 'dashboard', arg, b, c, d] = h.replace(/^#\/?/, '').split('?')[0].split('/');
  // Old Guide bookmarks: #/guide[/<id>] -> #/live[/<id>]
  if (page === 'guide') return { r: { page: 'live', arg: arg ? Number(arg) : null }, to: `#/live${arg ? '/' + arg : ''}` };
  // Old Favourites stub: #/favourites -> #/myzapp
  if (page === 'favourites') return { r: { page: 'myzapp', arg: null }, to: '#/myzapp' };
  // Old player links: #/movies/<id> -> #/vod/movie/<id>/play
  if (page === 'movies' && Number(arg)) return { r: { page: 'vod', kind: 'movie', arg: Number(arg), play: true }, to: `#/vod/movie/${Number(arg)}/play` };
  if (page === 'vod' && Number(b) > 0 && ['movie', 'person', 'series', 'episode', 'rec'].includes(arg)) {
    // an episode (and a DVR recording, dev99) has no page of its own: its link plays it
    const to = (arg === 'episode' || arg === 'rec') && c !== 'play' ? `#/vod/${arg}/${Number(b)}/play` : null;
    return { r: { page: 'vod', kind: arg, arg: Number(b), play: arg === 'episode' || arg === 'rec' || (arg === 'movie' && c === 'play') }, to };
  }
  if (page === 'vod') return { r: { page: 'movies', arg: null }, to: null };
  // #/collection/<key>?n=<raw name>: one TMDB collection's parts (the name finds it when the key changed)
  if (page === 'collection') return { r: { page, arg: null, ...collRoute(h) }, to: null };
  // #/dashboard = Catalog tab (All), #/dashboard/svc/<name> = one streaming service, .../all/<new|pop> = View all
  // of that service's Latest / Popular row, #/dashboard/server = Server tab. TV: every one of them is Home.
  if (page === 'dashboard') {
    if (tv) return { r: { page, arg: null, tab: 'catalog', svc: null, all: null }, to: arg ? '#/dashboard' : null };
    let svc = null;
    if (arg === 'svc' && b)
      try {
        svc = decodeURIComponent(b);
      } catch {}
    const all = svc && c === 'all' && (d === 'new' || d === 'pop') ? d : null;
    return { r: { page, arg: null, tab: arg === 'server' ? 'server' : 'catalog', svc, all }, to: null };
  }
  // #/pair?code=XXXXXX: approve a TV (its QR code opens this)
  if (page === 'pair') return { r: { page, arg: null, code: new URLSearchParams(h.split('?')[1] || '').get('code') || '' }, to: null };
  // #/myzapp/<row>: View all page of one My Zapp row
  if (page === 'myzapp') return { r: { page, arg: null, row: arg || '' }, to: null };
  // dev141: #/live/<ch>/full (TV launcher card, zapp://live/<ch>/full): that channel straight in the full-screen
  // player; the entry becomes #/live/<ch> so Back lands on the guide at that channel
  const lf = liveFull(h);
  if (lf != null) return { r: { page: 'live', arg: lf, full: true }, to: `#/live/${lf}` };
  return { r: { page: PAGES.includes(page) ? page : 'dashboard', arg: arg ? Number(arg) : null }, to: null };
}

/** Kid profile: only its pages (kidPages); a DVR recording plays (the server plays kid OK only). Else its Home
 *  when it has one (TV, 1.2.0.1), else Live. */
export function guardRoute(r, kidPages) {
  if (!kidPages || kidPages.includes(r.page) || (r.page === 'vod' && r.kind === 'rec')) return { r, to: null };
  if (kidPages.includes('dashboard')) return { r: { page: 'dashboard', arg: null, tab: 'catalog', svc: null, all: null }, to: '#/dashboard' };
  return { r: { page: 'live', arg: null }, to: '#/live' };
}

/** Cold start (TV) straight into a full-screen deep link: put Home under it so Back lands there, not on a blank
 *  page / app exit. Returns the hash list to write (replace the first, push the rest) or null. */
export function bootStack(r, to, kidPages) {
  if (!r.full || !to) return null;
  return [kidPages && !kidPages.includes('dashboard') ? '#/live' : '#/dashboard', to];
}

/** Rail items: nav = App.svelte NAV objects ({ id }). tv: the TV rail ids; kidPages: kid filter; recs: a
 *  recording exists (TV and kids show Recordings only then; desktop main profile always). */
export function railOf(nav, { tv = false, kidPages = null, recs = false } = {}) {
  return nav.filter(
    (n) => (!tv || TV_RAIL.includes(n.id)) && (!kidPages || kidPages.includes(n.id)) && (n.id !== 'recordings' || recs || (!tv && !kidPages)),
  );
}
