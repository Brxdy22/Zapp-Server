// Movies/Series sort + Refine menu: pure helpers (no Svelte, unit-tested in vodfilter.test.js).
// Sort keys are the backend's (catalog._sorts); `year`/`year_asc` stay valid for old links.
import { normQ } from './searchq.js';

// default when no sort was saved for the tab (sortpref.js keeps the last pick per tab and profile)
export const DEF_SORT = 'popular';
// menu order; labels: vodfilter.sort.<key> (menu), vodfilter.pill.<key> (pill)
// relevance: theme search rank, offered (and the default) only while a search query is set
export const REL = 'relevance';
// trending: TMDB weekly trending rank (daily server fetch), then Most popular (all of it without TMDB)
export const SORTS = [REL, 'added', 'added_asc', 'name', 'name_desc', 'rating', 'rating_asc', 'popular', 'trending', 'year', 'year_asc'];
export const RATINGS = ['', '5', '6', '7', '8'];
export const WATCH = ['', 'unwatched', 'progress', 'watched'];

export const okSort = (s, def = DEF_SORT) => (SORTS.includes(s) ? s : def);
export const okWatch = (s) => (WATCH.includes(s) ? s : '');
// min rating: 0 < r <= 10, as written ('7.5' from old links kept)
export function okRating(v) {
  const n = Number(v);
  return v && Number.isFinite(n) && n > 0 && n <= 10 ? String(v) : '';
}

// Sorts the menu offers: Best match only with a query
export const menuSorts = (hasQ) => (hasQ ? SORTS : SORTS.filter((s) => s !== REL));

// Sort after the query changed from had to has (non-empty): a new search starts at Best match unless
// another sort was picked; clearing the search leaves Best match for the default.
// def: the tab's default (its saved sort).
export function sortForQuery(sort, had, has, def = DEF_SORT) {
  if (has && !had && sort === def) return REL;
  if (!has && sort === REL) return def;
  return sort;
}

// Filter state from a hash query (URLSearchParams). minr = new name, r = old links.
// A link with q= and no sort= ("See all" from the search box) opens at Best match.
// def: the sort a link without sort= opens at (the tab's saved sort).
export function parseRefine(p, def = DEF_SORT) {
  return {
    sort: okSort(p.get('sort') || ((p.get('q') || '').trim() ? REL : def), def),
    r: okRating(p.get('minr') || p.get('r') || ''),
    ws: okWatch(p.get('ws') || ''),
  };
}

// Hash query side (defaults left out; def = the tab's saved sort)
export function refineHash(p, f, def = DEF_SORT) {
  if (f.sort !== def) p.set('sort', f.sort);
  if (f.r) p.set('minr', f.r);
  if (f.ws) p.set('ws', f.ws);
}

// API side: backend default sort is `year`, so `added` is always sent
export function refineApi(p, f) {
  if (f.sort !== 'year') p.set('sort', f.sort);
  if (f.r) p.set('min_rating', f.r);
  if (f.ws) p.set('ws', f.ws);
}

// "In a collection" chip (Movies tab only): hash and API both coll=1; series never filter on it
export const parseColl = (p, movies = true) => movies && p.get('coll') === '1';
export function collQ(p, on) {
  if (on) p.set('coll', '1');
}

// dev111: the whole grid filter <-> hash / API query (Movies.svelte and the smart home rows share these, so a
// saved row asks the server exactly what the grid asks). f: {sort, r, ws, q, c, yf, yt, g: [], gm, coll}.
export const yr = (v) => (/^\d{4}$/.test(String(v ?? '').trim()) ? String(v).trim() : '');
export function parseFilter(p, def = DEF_SORT, movies = true) {
  return {
    ...parseRefine(p, def), // sort, r (minr, or r on old links), ws
    q: p.get('q') || '',
    c: p.get('c') || '',
    yf: p.get('yf') || '',
    yt: p.get('yt') || '',
    g: (p.get('g') || '').split(',').filter(Boolean),
    gm: p.get('gm') === 'any' ? 'any' : 'all',
    coll: parseColl(p, movies),
  };
}
// API query (no page) of a filter state
export function filterApi(f) {
  const p = new URLSearchParams();
  refineApi(p, f);
  if (normQ(f.q)) p.set('q', normQ(f.q));
  if (f.c) p.set('category', f.c);
  if (yr(f.yf)) p.set('year_from', yr(f.yf));
  if (yr(f.yt)) p.set('year_to', yr(f.yt));
  if (f.g.length) p.set('genre', f.g.join(','));
  if (f.g.length > 1 && f.gm === 'any') p.set('gmode', 'any');
  collQ(p, f.coll);
  return p.toString();
}
// hash query of a filter state (def: the tab's saved sort, left out; null = always written)
export function filterHash(f, def = DEF_SORT) {
  const p = new URLSearchParams();
  refineHash(p, f, def);
  if (normQ(f.q)) p.set('q', normQ(f.q));
  if (f.c) p.set('c', f.c);
  if (yr(f.yf)) p.set('yf', yr(f.yf));
  if (yr(f.yt)) p.set('yt', yr(f.yt));
  if (f.g.length) p.set('g', f.g.join(','));
  if (f.gm === 'any') p.set('gm', 'any');
  collQ(p, f.coll);
  return p.toString();
}

// Count of Refine filters on (the pill badge)
export const refineCount = (f) => (f.r ? 1 : 0) + (f.ws ? 1 : 0);

// Menu keyboard: index of the next focusable row (wraps), -1 = key not handled
export function menuMove(key, i, n) {
  if (!n) return -1;
  if (key === 'ArrowDown') return i < 0 ? 0 : (i + 1) % n;
  if (key === 'ArrowUp') return i < 0 ? n - 1 : (i - 1 + n) % n;
  if (key === 'Home') return 0;
  if (key === 'End') return n - 1;
  return -1;
}

// Fixed placement of a w x h box under (or above) anchor rect r, inside the viewport (16px gutter).
// align 'end': right edges line up (the Refine pill sits on the right).
export function placeBox(r, w, h, vw, vh, align = 'end') {
  const g = 16;
  w = Math.min(w, vw - 2 * g);
  let left = align === 'end' ? r.right - w : r.left;
  left = Math.max(g, Math.min(left, vw - w - g));
  const below = vh - r.bottom - 12;
  const up = below < Math.min(h, 240) && r.top > below;
  const max = Math.max(120, up ? r.top - 18 : below - 6);
  return up ? { left, bottom: vh - r.top + 6, w, max } : { left, top: r.bottom + 6, w, max };
}

// Flyout beside a menu row: right of the menu if it fits, else left, else null (open inline instead)
export function placeSide(menu, row, w, vw, vh) {
  const g = 8;
  let left;
  if (menu.right + 4 + w <= vw - g) left = menu.right + 4;
  else if (menu.left - 4 - w >= g) left = menu.left - 4 - w;
  else return null;
  const top = Math.max(g, Math.min(row.top - 6, vh - 260));
  return { left, top, w };
}

/**
 * Series card marks from the played marks' episodes (PL.d.e: id -> [share, updated, series id, resume spot]):
 * series id -> finished episodes, for every series with an episode started. Same rule as the server's watch
 * filter (Playback.watch_marks): finished, or past the near-end mark (no resume spot) counts as watched.
 */
export function seriesMarks(e) {
  const s = {};
  for (const id in e) {
    const v = e[id];
    if (v[2]) s[v[2]] = (s[v[2]] || 0) + (v[0] >= 1 || !v[3] ? 1 : 0);
  }
  return s;
}

/** One series card's mark: 1 = all episodes watched, 0-1 = watched share (min 0.04 so a started one shows), null = none. */
export function seriesMark(done, eps) {
  if (done == null) return null;
  if (eps > 0 && done >= eps) return 1;
  return eps > 0 ? Math.max(0.04, Math.min(0.99, done / eps)) : 0.04;
}
