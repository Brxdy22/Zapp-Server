// Pure helpers for the Dashboard Catalog tab rows (Apple TV+ style): Continue watching labels, Top 10
// split per kind, genre tile tints, Live card progress, the billboard poster wall, the section title
// links. No DOM, no Svelte: node --test frontend/src/catrows.test.js.

// TMDB TV-only genre names (the index stores them as is); their links open the Series list
export const TV_GENRES = ['Action & Adventure', 'Kids', 'News', 'Reality', 'Sci-Fi & Fantasy', 'Soap', 'Talk', 'War & Politics'];
const TV = new Set(TV_GENRES);

/** "S3E18 · Title" / "S3E18" -> {s: 3, e: 18}; anything else -> null */
export function epCode(sub) {
  const m = /^S(\d+)E(\d+)(?!\d)/.exec(sub || '');
  return m ? { s: +m[1], e: +m[2] } : null;
}

/** watched share 0..1 (0 when the duration is unknown) */
export const fracOf = (pos, dur) => (dur > 0 ? Math.min(1, Math.max(0, (pos || 0) / dur)) : 0);

/** Continue watching card progress 0..1, null for a "next up" episode (not started) or no duration */
export const contProg = (r) => (r?.next || !(r?.dur > 0) ? null : fracOf(r.pos, r.dur));

/** short duration: "1h 2m", "12m", "<1m" (s seconds) */
export function shortDur(s) {
  s = Math.max(0, Math.round(s || 0));
  const h = Math.floor(s / 3600),
    m = Math.floor((s % 3600) / 60);
  return h ? (m ? `${h}h ${m}m` : `${h}h`) : m ? `${m}m` : '<1m';
}

/** live programme {start, end (ISO), title} at now (s) -> {f: 0..1, left: s} | null */
export function liveProg(p, now) {
  if (!p) return null;
  const a = Date.parse(p.start) / 1000,
    b = Date.parse(p.end) / 1000;
  if (!(b > a) || now < a || now >= b) return null;
  return { f: (now - a) / (b - a), left: b - now };
}

/** first n items of one kind, order kept (popular list -> Top 10 movies / series) */
export const topByKind = (list, kind, n = 10) => (list || []).filter((c) => c.kind === kind).slice(0, n);

// genre tile tint hues (deg); unknown names get a stable hash hue
const HUE = {
  Action: 8, Adventure: 32, Animation: 300, Comedy: 45, Crime: 220, Documentary: 150, Drama: 265, Family: 330,
  Fantasy: 280, History: 30, Horror: 355, Music: 315, Mystery: 245, Romance: 340, 'Science Fiction': 195,
  'TV Movie': 200, Thriller: 175, War: 90, Western: 25, Kids: 50, Reality: 285, News: 210, Soap: 320, Talk: 170,
  'Action & Adventure': 15, 'Sci-Fi & Fantasy': 190, 'War & Politics': 100,
};
export function genreHue(name) {
  if (name in HUE) return HUE[name];
  let h = 0;
  for (const ch of String(name || '')) h = (h * 31 + ch.codePointAt(0)) >>> 0;
  return h % 360;
}

/** list page of a genre: TV-only genres open Series, the rest Movies (kind from the tile when given) */
export function genreHref(name, kind = '') {
  const page = kind === 'series' || (!kind && TV.has(name)) ? 'series' : 'movies';
  return `#/${page}?g=${encodeURIComponent(name)}`;
}

/** poster wall: up to n distinct poster URLs from the lists (in order), cycled to fill n when there are
 * at least min distinct ones; fewer than min -> [] (no wall) */
export function wallPosters(lists, n = 30, min = 8) {
  const seen = new Set();
  for (const l of lists) for (const c of l || []) if (c?.poster && seen.size < n) seen.add(c.poster);
  const u = [...seen];
  if (u.length < min) return [];
  const out = [];
  for (let k = 0; out.length < n; k++) out.push(u[k % u.length]);
  return out;
}

/** section title link ("Title >") of a Catalog box id, or null when the box has no full list */
export function boxLink(id) {
  if (id.startsWith('g:')) return genreHref(id.slice(2));
  return (
    {
      continue: '#/myzapp/continue',
      'top-movies': '#/movies?sort=popular',
      'top-series': '#/series?sort=popular',
      popular: '#/movies?sort=popular',
      new: '#/movies?sort=year',
      added: '#/movies?sort=added',
      'recent-channels': '#/live',
    }[id] || null
  );
}
