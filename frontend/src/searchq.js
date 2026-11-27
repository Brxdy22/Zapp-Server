// One query cleanup for every search field: the Dashboard search box (CatSearch) and the Movies / Series grids.
// Same rule as the backend (search.clean_q): whitespace runs -> one space, trimmed, at most MAX_Q chars. Matching
// itself is server-side through search.fold / search.qforms (case, accents, punctuation never decide a match; dev80.1:
// apostrophes in any spelling are dropped, so "Dont" = "Don't" = "Don’t", "OBrien" = "O'Brien"). Keep the query's
// apostrophes as typed here: the backend uses them ("don't" also tries "don t").
export const MAX_Q = 100;
export const normQ = (s) => String(s ?? '').trim().replace(/\s+/g, ' ').slice(0, MAX_Q);

// dev80: Movies / Series grid answer -> matches of the query that the grid's filters (category, years, rating,
// genres, watch status, collection) hide; the backend sends `all` only then. The Dashboard box never filters.
export const hiddenBy = (d) => (d && d.all > d.count ? d.all - d.count : 0);

// "Search all" on the hint: every filter off, the query and the sort stay
export const SEARCH_ALL = Object.freeze({ c: '', r: '', ws: '', yf: '', yt: '', gm: 'all', coll: false });
export const searchAll = (f) => Object.assign(f, SEARCH_ALL, { g: [] });
