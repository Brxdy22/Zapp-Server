// Dashboard Catalog tab box catalogue (kept out of the lazy DashCatalog chunk: the header's layout
// buttons need it before that chunk loads). Default view: billboard on top, then the earlier fixed
// sections in their old order, full width stacked. flush: content runs edge to edge. plain: Netflix-style
// row (no box frame when the layout is locked); nohead: no title bar when locked (content has its own).
export const CAT_BOXES = {
  hero: { title: 'Spotlight', desc: 'Rotating billboard: titles in progress, then popular movies and series', flush: true, plain: true, nohead: true },
  nowplaying: { title: 'Now playing', desc: 'What plays in Zapp right now, with progress', flush: true },
  tiles: { title: 'Watch time', desc: 'Today, week, 30 days, all time, streak, busiest day' },
  continue: { title: 'Continue watching', desc: 'Titles in progress (with progress bar), then recently watched', plain: true },
  popular: { title: 'Top 10 popular now', desc: 'The 10 most popular movies and series in the library, ranked (Popular sort order)', plain: true },
  'recent-channels': { title: 'Recent channels', desc: 'Live channels watched lately', plain: true },
  'top-titles': { title: 'Top titles', sub: '30 days', desc: 'Most watched movies and series, 30 days' },
  'top-channels': { title: 'Top channels', sub: '30 days', desc: 'Most watched live channels, 30 days' },
  charts: { title: 'Watch time per day', sub: '30 days', desc: 'Bar chart of daily watch time, with a table' },
  heatmap: { title: 'When you watch', sub: '30 days', desc: 'Weekday by hour heatmap' },
  split: { title: 'What you watch', sub: '30 days', desc: 'Live TV, movies and episodes share' },
  later: { title: 'Watch later', desc: 'Movies and series you saved for later, newest first (hidden when empty)', plain: true },
  'continue-compact': { title: 'Continue watching', sub: 'compact', desc: 'Titles in progress as small tiles, one row', plain: true },
  because: { title: 'Because you watched', desc: 'Up to 3 rows of picks like your latest watched titles', plain: true, nohead: true },
  new: { title: 'New releases', desc: 'Newest movies and series in the library, by release year', plain: true },
  added: { title: 'Recently added', desc: 'Movies and series added to the library lately', plain: true },
  library: { title: 'Library', desc: 'Channel, movie and series counts, TMDB match, index age', small: true },
};
// One box per TMDB genre (exact names the index stores): movie genres (series share many), then TV-only ones.
const MOVIE_GENRES = ['Action', 'Adventure', 'Animation', 'Comedy', 'Crime', 'Documentary', 'Drama', 'Family', 'Fantasy',
  'History', 'Horror', 'Music', 'Mystery', 'Romance', 'Science Fiction', 'TV Movie', 'Thriller', 'War', 'Western'];
const TV_GENRES = ['Action & Adventure', 'Kids', 'News', 'Reality', 'Sci-Fi & Fantasy', 'Soap', 'Talk', 'War & Politics'];
for (const g of MOVIE_GENRES) CAT_BOXES[`g:${g}`] = { title: g, desc: `Genre row: ${g} movies and series`, plain: true };
for (const g of TV_GENRES) CAT_BOXES[`g:${g}`] = { title: g, desc: `Genre row: ${g} series (TV genre)`, plain: true };

const OLD = ['hero', 'nowplaying', 'tiles', 'continue', 'popular', 'recent-channels', 'top-titles', 'top-channels',
  'charts', 'heatmap', 'split', 'library'];
const GENRES_ON = ['Action', 'Comedy', 'Drama', 'Thriller', 'Science Fiction', 'Animation'].map((g) => `g:${g}`);
// Default view: old order, Watch later after Continue watching, the new rows after Popular. continue-compact and the other genres via Add box.
export const CAT_DEFAULTS = [...OLD.slice(0, 4), 'later', OLD[4], 'because', 'new', 'added', ...GENRES_ON, ...OLD.slice(5)];
