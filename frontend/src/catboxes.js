// Dashboard Catalog tab box catalogue (kept out of the lazy DashCatalog chunk: the header's layout
// buttons need it before that chunk loads). Default view: billboard on top, then the earlier fixed
// sections in their old order, full width stacked. flush: content runs edge to edge.
export const CAT_BOXES = {
  hero: { title: 'Spotlight', desc: 'Rotating billboard: titles in progress, then popular movies and series', flush: true },
  nowplaying: { title: 'Now playing', desc: 'What plays in Zapp right now, with progress', flush: true },
  tiles: { title: 'Watch time', desc: 'Today, week, 30 days, all time, streak, busiest day' },
  continue: { title: 'Continue watching', desc: 'Titles in progress (with progress bar), then recently watched' },
  popular: { title: 'Popular now', desc: 'Popular movies and series in the library (same order as the Popular sort)' },
  'recent-channels': { title: 'Recent channels', desc: 'Live channels watched lately' },
  'top-titles': { title: 'Top titles', sub: '30 days', desc: 'Most watched movies and series, 30 days' },
  'top-channels': { title: 'Top channels', sub: '30 days', desc: 'Most watched live channels, 30 days' },
  charts: { title: 'Watch time per day', sub: '30 days', desc: 'Bar chart of daily watch time, with a table' },
  heatmap: { title: 'When you watch', sub: '30 days', desc: 'Weekday by hour heatmap' },
  split: { title: 'What you watch', sub: '30 days', desc: 'Live TV, movies and episodes share' },
  library: { title: 'Library', desc: 'Channel, movie and series counts, TMDB match, index age', small: true },
};
export const CAT_DEFAULTS = Object.keys(CAT_BOXES);
