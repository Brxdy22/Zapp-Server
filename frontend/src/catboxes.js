// Dashboard Catalog tab box catalogue (kept out of the lazy DashCatalog chunk: the header's layout
// buttons need it before that chunk loads). Default view: billboard on top, then the earlier fixed
// sections in their old order, full width stacked. flush: content runs edge to edge. plain: Netflix-style
// row (no box frame when the layout is locked); nohead: no title bar when locked (content has its own).
// Boxes added in 0.5 (Apple TV+ style rows) take title / desc from en.json via getters (follow the language).
import { t } from './i18n.svelte.js';
import { TV_GENRES } from './catrows.js';

// tx(titleKey, descKey, flags, vars): title / desc (and sub, a key) as getters, so they follow the language.
export const tx = (title, desc, flags = {}, vars) => {
  const { sub, ...rest } = flags;
  const o = {
    get title() {
      return t(title, vars);
    },
    get desc() {
      return t(desc, vars);
    },
  };
  if (sub) Object.defineProperty(o, 'sub', { get: () => t(sub), enumerable: true });
  return Object.assign(o, rest);
};
// genre box: the genre name stays as stored (TMDB data), only the description is translated
const gx = (g, desc) => ({
  title: g,
  get desc() {
    return t(desc, { g });
  },
  plain: true,
});
const D30 = 'catalog.box.days30';
export const CAT_BOXES = {
  hero: tx('catalog.box.spotlight', 'catalog.box.spotlightDesc', { flush: true, plain: true, nohead: true }),
  nowplaying: tx('catalog.box.nowPlaying', 'catalog.box.nowPlayingDesc', { flush: true }),
  tiles: tx('catalog.box.tiles', 'catalog.box.tilesDesc'),
  popular: tx('catalog.box.popular', 'catalog.box.popularDesc', { plain: true }),
  'recent-channels': tx('catalog.box.live', 'catalog.box.liveDesc', { plain: true }),
  continue: tx('catalog.box.continue', 'catalog.box.continueDesc', { plain: true }),
  'top-movies': tx('catalog.box.topMovies', 'catalog.box.topMoviesDesc', { plain: true }),
  'top-series': tx('catalog.box.topSeries', 'catalog.box.topSeriesDesc', { plain: true }),
  genres: tx('catalog.box.genres', 'catalog.box.genresDesc', { plain: true }),
  'top-titles': tx('catalog.box.topTitles', 'catalog.box.topTitlesDesc', { sub: D30 }),
  'top-channels': tx('catalog.box.topChannels', 'catalog.box.topChannelsDesc', { sub: D30 }),
  charts: tx('catalog.box.charts', 'catalog.box.chartsDesc', { sub: D30 }),
  heatmap: tx('catalog.box.heatmap', 'catalog.box.heatmapDesc', { sub: D30 }),
  split: tx('catalog.box.split', 'catalog.box.splitDesc', { sub: D30 }),
  smart: tx('catalog.box.smart', 'catalog.box.smartDesc', { plain: true, nohead: true }), // dev111: saved smart rows
  because: tx('catalog.box.because', 'catalog.box.becauseDesc', { plain: true, nohead: true }),
  collections: tx('catalog.box.collections', 'catalog.box.collectionsDesc', { plain: true }),
  trakt: tx('catalog.box.trakt', 'catalog.box.traktDesc', { plain: true }), // dev116: Trakt watchlist (linked only)
  new: tx('catalog.box.new', 'catalog.box.newDesc', { plain: true }),
  added: tx('catalog.box.added', 'catalog.box.addedDesc', { plain: true }),
  library: tx('catalog.box.library', 'catalog.box.libraryDesc', { small: true }),
};
// One box per TMDB genre (exact names the index stores): movie genres (series share many), then TV-only ones.
const MOVIE_GENRES = ['Action', 'Adventure', 'Animation', 'Comedy', 'Crime', 'Documentary', 'Drama', 'Family', 'Fantasy',
  'History', 'Horror', 'Music', 'Mystery', 'Romance', 'Science Fiction', 'TV Movie', 'Thriller', 'War', 'Western'];
for (const g of MOVIE_GENRES) CAT_BOXES[`g:${g}`] = gx(g, 'catalog.box.genreDesc');
for (const g of TV_GENRES) CAT_BOXES[`g:${g}`] = gx(g, 'catalog.box.genreTvDesc');

const OLD = ['hero', 'nowplaying', 'tiles', 'popular', 'recent-channels', 'top-titles', 'top-channels',
  'charts', 'heatmap', 'split', 'library'];
const GENRES_ON = ['Action', 'Comedy', 'Drama', 'Thriller', 'Science Fiction', 'Animation'].map((g) => `g:${g}`);
// Default view (Apple TV+ style, 0.5): billboard, Continue watching, Top 10 movies / series, new rows,
// Live cards, genre tiles, genre rows, then the stats boxes. The mixed Top 10 (popular) and other genres
// via Add box. A saved custom layout keeps its own order (new boxes wait in Add box).
export const CAT_DEFAULTS = ['hero', 'continue', 'smart', 'trakt', 'nowplaying', 'top-movies', 'top-series', 'new', 'because',
  'collections', 'recent-channels', 'genres', 'added', ...GENRES_ON, ...OLD.slice(2, 3), ...OLD.slice(5)];

// dev111: boxes a saved custom Catalog layout gets too (boxauto.withAuto), unless removed there
export const CAT_AUTO = ['smart', 'trakt']; // dev116: + Trakt watchlist

// Streaming service sub tab boxes (one saved layout per service, same engine as the All tab).
export const SVC_BOXES = {
  hero: tx('catalog.box.spotlight', 'catalog.svc.spotlightDesc', { flush: true, plain: true, nohead: true }),
  browse: tx('catalog.svc.browse', 'catalog.svc.browseDesc', { small: true, plain: true, nohead: true }),
  new: tx('catalog.svc.latest', 'catalog.svc.latestDesc', { plain: true }),
  pop: tx('catalog.svc.popular', 'catalog.svc.popularDesc', { plain: true }),
};
// Genre rows of the service (shelf svc:<name>:g:<Genre>, same genre list as the All tab); a genre the
// service has no titles in hides when the layout is locked (.shelf-void).
for (const g of [...MOVIE_GENRES, ...TV_GENRES]) {
  SVC_BOXES[`g:${g}`] = gx(g, 'catalog.svc.genreDesc');
}
export const SVC_DEFAULTS = ['hero', 'browse', 'new', 'pop', ...['Action', 'Comedy', 'Drama', 'Thriller'].map((g) => `g:${g}`)];

// Streaming services (Catalog sub tabs, #/dashboard/svc/<name>): GET /api/vod/services (Dispatcharr VOD
// categories named per service, in tab order). The last answer is kept in localStorage so the sub tab bar
// is there on first paint; one refresh per Dashboard mount, when the Catalog tab is shown.
const SVC_KEY = 'zapp.dashcat.svc';
export function cachedServices() {
  try {
    return JSON.parse(localStorage.getItem(SVC_KEY) || '[]');
  } catch {
    return [];
  }
}
// cb(list) on a usable answer, done() once the request settles either way; returns the abort cleanup for $effect
export function loadServices(cb, done = null) {
  const ctl = new AbortController();
  fetch('/api/vod/services', { signal: ctl.signal })
    .then((r) => (r.ok ? r.json() : null))
    .then((d) => {
      if (!d || !Array.isArray(d.services) || (!d.ready && !d.services.length)) return;
      try {
        localStorage.setItem(SVC_KEY, JSON.stringify(d.services));
      } catch {}
      cb(d.services);
    })
    .catch(() => {})
    .finally(() => done?.());
  return () => ctl.abort();
}
