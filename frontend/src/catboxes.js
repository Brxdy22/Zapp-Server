// Dashboard Catalog tab box catalogue (kept out of the lazy DashCatalog chunk: the header's layout
// buttons need it before that chunk loads). Default view: billboard on top, then the earlier fixed
// sections in their old order, full width stacked. flush: content runs edge to edge. plain: Netflix-style
// row (no box frame when the layout is locked); nohead: no title bar when locked (content has its own).
// Boxes added in 0.5 (Apple TV+ style rows) take title / desc from en.json via getters (follow the language).
import { t } from './i18n.svelte.js';
import { TV_GENRES } from './catrows.js';

const tx = (title, desc, flags) => ({
  get title() {
    return t(title);
  },
  get desc() {
    return t(desc);
  },
  ...flags,
});
export const CAT_BOXES = {
  hero: { title: 'Spotlight', desc: 'Rotating billboard: titles in progress, then popular movies and series', flush: true, plain: true, nohead: true },
  nowplaying: { title: 'Now playing', desc: 'What plays in Zapp right now, with progress', flush: true },
  tiles: { title: 'Watch time', desc: 'Today, week, 30 days, all time, streak, busiest day' },
  popular: { title: 'Top 10 popular now', desc: 'The 10 most popular movies and series in the library, ranked (Popular sort order)', plain: true },
  'recent-channels': tx('catalog.box.live', 'catalog.box.liveDesc', { plain: true }),
  continue: tx('catalog.box.continue', 'catalog.box.continueDesc', { plain: true }),
  'top-movies': tx('catalog.box.topMovies', 'catalog.box.topMoviesDesc', { plain: true }),
  'top-series': tx('catalog.box.topSeries', 'catalog.box.topSeriesDesc', { plain: true }),
  genres: tx('catalog.box.genres', 'catalog.box.genresDesc', { plain: true }),
  'top-titles': { title: 'Top titles', sub: '30 days', desc: 'Most watched movies and series, 30 days' },
  'top-channels': { title: 'Top channels', sub: '30 days', desc: 'Most watched live channels, 30 days' },
  charts: { title: 'Watch time per day', sub: '30 days', desc: 'Bar chart of daily watch time, with a table' },
  heatmap: { title: 'When you watch', sub: '30 days', desc: 'Weekday by hour heatmap' },
  split: { title: 'What you watch', sub: '30 days', desc: 'Live TV, movies and episodes share' },
  because: { title: 'Because you watched', desc: 'Up to 3 rows of picks like your latest watched titles', plain: true, nohead: true },
  new: { title: 'New releases', desc: 'Newest movies and series in the library, by release year', plain: true },
  added: { title: 'Recently added', desc: 'Movies and series added to the library lately', plain: true },
  library: { title: 'Library', desc: 'Channel, movie and series counts, TMDB match, index age', small: true },
};
// One box per TMDB genre (exact names the index stores): movie genres (series share many), then TV-only ones.
const MOVIE_GENRES = ['Action', 'Adventure', 'Animation', 'Comedy', 'Crime', 'Documentary', 'Drama', 'Family', 'Fantasy',
  'History', 'Horror', 'Music', 'Mystery', 'Romance', 'Science Fiction', 'TV Movie', 'Thriller', 'War', 'Western'];
for (const g of MOVIE_GENRES) CAT_BOXES[`g:${g}`] = { title: g, desc: `Genre row: ${g} movies and series`, plain: true };
for (const g of TV_GENRES) CAT_BOXES[`g:${g}`] = { title: g, desc: `Genre row: ${g} series (TV genre)`, plain: true };

const OLD = ['hero', 'nowplaying', 'tiles', 'popular', 'recent-channels', 'top-titles', 'top-channels',
  'charts', 'heatmap', 'split', 'library'];
const GENRES_ON = ['Action', 'Comedy', 'Drama', 'Thriller', 'Science Fiction', 'Animation'].map((g) => `g:${g}`);
// Default view (Apple TV+ style, 0.5): billboard, Continue watching, Top 10 movies / series, new rows,
// Live cards, genre tiles, genre rows, then the stats boxes. The mixed Top 10 (popular) and other genres
// via Add box. A saved custom layout keeps its own order (new boxes wait in Add box).
export const CAT_DEFAULTS = ['hero', 'continue', 'nowplaying', 'top-movies', 'top-series', 'new', 'because',
  'recent-channels', 'genres', 'added', ...GENRES_ON, ...OLD.slice(2, 3), ...OLD.slice(5)];

// Streaming service sub tab boxes (one saved layout per service, same engine as the All tab).
export const SVC_BOXES = {
  hero: { title: 'Spotlight', desc: 'Billboard with the service\'s top titles', flush: true, plain: true, nohead: true },
  browse: { title: 'All titles', desc: 'Links to every movie and series on the service', small: true, plain: true, nohead: true },
  new: { title: 'Latest', desc: 'Newest titles on the service', plain: true },
  pop: { title: 'Popular', desc: 'Most popular titles on the service', plain: true },
};
// Genre rows of the service (shelf svc:<name>:g:<Genre>, same genre list as the All tab); a genre the
// service has no titles in hides when the layout is locked (.shelf-void).
for (const g of [...MOVIE_GENRES, ...TV_GENRES]) {
  SVC_BOXES[`g:${g}`] = { title: g, desc: `Genre row: ${g} titles on the service`, plain: true };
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
