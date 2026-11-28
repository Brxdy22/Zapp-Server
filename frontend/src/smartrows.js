// dev111 (F3): smart home rows = saved Movies / Series Refine filters, per profile (prefs smartRows, validated in
// backend profiles._smart). Pure list ops + filter <-> stored form (unit-tested in smartrows.test.js); live state
// in smartrows.svelte.js. A row: {id, name, kind: 'movie' | 'series', on, f}; f = the grid's hash keys (sort, minr,
// ws, q, c, yf, yt, g: [], gm, coll), so "See all" is the grid hash and the row request is the grid's API query
// (vodfilter.parseFilter -> filterApi, the same code Movies.svelte runs).
import { parseFilter, filterApi, filterHash, DEF_SORT } from './vodfilter.js';

export const MAX = 12; // = profiles.SMART_MAX
export const NAME_MAX = 40; // = profiles.SMART_NAME
export const KINDS = ['movie', 'series'];

/** Name as the server stores it: control chars out, spaces folded, trimmed, at most NAME_MAX. */
export const cleanName = (s) =>
  String(s ?? '')
    .replace(/[\x00-\x1f\x7f]+/g, ' ')
    .split(/\s+/)
    .filter(Boolean)
    .join(' ')
    .slice(0, NAME_MAX)
    .trim();

/** '' ok, else an error key (smart.err.<key>). */
export function nameErr(s, list, but = null) {
  const n = cleanName(s);
  if (!n) return 'empty';
  if (String(s).trim().length > NAME_MAX + 8) return 'long';
  if ((list || []).some((r) => r.id !== but && r.name.toLowerCase() === n.toLowerCase())) return 'exists';
  if (but == null && (list || []).length >= MAX) return 'limit';
  return '';
}

/** Stored filter (hash keys, sort always written) from a grid filter state. */
export function toStored(f) {
  const o = Object.fromEntries(new URLSearchParams(filterHash(f, null)));
  if (o.g) o.g = o.g.split(',').filter(Boolean);
  return o;
}

/** Grid filter state from a stored filter (unknown / bad values fall back like an old link would). */
export function fromStored(sf, kind) {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(sf || {})) {
    if (Array.isArray(v)) {
      if (v.length) p.set(k, v.join(','));
    } else if (v != null && v !== '') p.set(k, String(v));
  }
  return parseFilter(p, DEF_SORT, kind !== 'series');
}

const PATH = { movie: 'movies', series: 'series' };
/** The row request: GET /api/vod/<movies|series>/row?<grid API query>. */
export function rowUrl(r) {
  const q = filterApi(fromStored(r.f, r.kind));
  return `/api/vod/${PATH[r.kind] || 'movies'}/row${q ? '?' + q : ''}`;
}
/** "See all": the grid with the filter (sort always in the hash, so the tab's saved sort never replaces it). */
export function rowHref(r) {
  const q = filterHash(fromStored(r.f, r.kind), null);
  return `#/${PATH[r.kind] || 'movies'}${q ? '?' + q : ''}`;
}

/** Short default name from the filter (TV: saving needs no typing). tr(key, vars) = i18n t. */
export function suggestName(f, kind, tr) {
  const parts = [];
  if (f.q) parts.push(`“${f.q}”`);
  if (f.g?.length) parts.push(f.g.slice(0, 2).join(f.gm === 'any' ? ' / ' : ' + '));
  if (f.c) parts.push(f.c);
  if (f.yf && f.yt) parts.push(f.yf === f.yt ? f.yf : `${f.yf}–${f.yt}`);
  else if (f.yf) parts.push(`${f.yf}+`);
  else if (f.yt) parts.push(`–${f.yt}`);
  if (f.r) parts.push(`${f.r}★+`);
  if (f.ws) parts.push(tr(`vodfilter.watch.${f.ws}`));
  if (f.coll) parts.push(tr('smart.inColl'));
  const base = parts.length ? parts.join(' · ') : tr(`vodfilter.sort.${f.sort}`);
  return cleanName(`${base} ${tr(kind === 'series' ? 'smart.series' : 'smart.movies')}`);
}

/** A new id: 8 base36 chars, unique in list. */
export function newId(list, rnd = Math.random) {
  for (;;) {
    const id = Array.from({ length: 8 }, () => '0123456789abcdefghijklmnopqrstuvwxyz'[Math.floor(rnd() * 36)]).join('');
    if (!(list || []).some((r) => r.id === id)) return id;
  }
}

// List ops: a new array (or the same one when nothing changes, so callers skip the save)
export function addRow(list, name, kind, f, id) {
  list = list || [];
  if (list.length >= MAX || !cleanName(name) || !KINDS.includes(kind)) return list;
  return [...list, { id: id ?? newId(list), name: cleanName(name), kind, on: true, f: toStored(f) }];
}
export function renameRow(list, id, name) {
  const n = cleanName(name);
  if (!n || !(list || []).some((r) => r.id === id && r.name !== n)) return list;
  return list.map((r) => (r.id === id ? { ...r, name: n } : r));
}
export const removeRow = (list, id) => ((list || []).some((r) => r.id === id) ? list.filter((r) => r.id !== id) : list);
export function toggleRow(list, id) {
  if (!(list || []).some((r) => r.id === id)) return list;
  return list.map((r) => (r.id === id ? { ...r, on: !r.on } : r));
}
export function moveRow(list, id, dir) {
  const i = (list || []).findIndex((r) => r.id === id);
  const j = i + dir;
  if (i < 0 || j < 0 || j >= list.length) return list;
  const o = list.slice();
  [o[i], o[j]] = [o[j], o[i]];
  return o;
}
/** Rows shown on the home, saved order. */
export const shown = (list) => (Array.isArray(list) ? list.filter((r) => r && r.on !== false && KINDS.includes(r.kind)) : []);
