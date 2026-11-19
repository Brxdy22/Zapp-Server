// Collections (title page chip + "In this collection" row, collection page #/collection/<key>?n=<name>).
// Pure helpers, unit tested in coll.test.js. Data: GET /api/vod/collection?key=&name= (cached Body, ETag).

// Page link: the key, plus the raw name (the server finds it by name when a rebuild re-keyed it)
export const collHref = (c) => `#/collection/${encodeURIComponent(c?.key || '')}${c?.name ? `?n=${encodeURIComponent(c.name)}` : ''}`;

// API URL for a chip / route ({key, name}); empty both -> ''
export function collUrl(key, name) {
  const q = new URLSearchParams();
  if (key) q.set('key', key);
  if (name) q.set('name', name);
  const s = q.toString();
  return s ? `/api/vod/collection?${s}` : '';
}

// #/collection/<key>?n=<name> -> {key, name} (bad escapes: the raw text)
export function collRoute(hash) {
  const h = (hash || '').replace(/^#\/?/, '');
  const [path, qs = ''] = h.split('?');
  const seg = path.split('/')[1] || '';
  let key = seg;
  try {
    key = decodeURIComponent(seg);
  } catch {}
  return { key, name: new URLSearchParams(qs).get('n') || '' };
}

// Row / grid tiles from the server parts: cur = the title page's movie (same id, or a provider copy: same TMDB
// id), dim = finished by this profile. played = the client's played marks (PL.d.m: id -> [share, ...]) once loaded
// (fresher: Mark watched shows at once), else null. The server's w flag also counts (it sees provider copies) unless
// the marks hold this id as not finished.
// Nothing else changes (unchanged parts keep their object).
export function collTiles(parts, cur = null, curTmdb = null, played = null) {
  return (parts || []).map((p) => {
    const isCur = p.id === cur || (curTmdb != null && p.tmdb === curTmdb);
    const m = played?.[p.id];
    const dim = m ? m[0] >= 1 : !!p.w;
    return isCur || dim ? { ...p, cur: isCur || undefined, dim: dim || undefined } : p;
  });
}

// Play next on the collection page: the first part (by year) not finished, else the first one; null when empty
export function nextPart(tiles) {
  if (!tiles?.length) return null;
  return tiles.find((p) => !p.dim) || tiles[0];
}

// Small client cache for the title page row / collection page (5 min, in-flight shared, failures dropped)
const TTL = 300000;
const cache = new Map();
/** Forget the cached answer for url (the header art arrived later: next getColl asks the server). */
export const dropColl = (url) => void cache.delete(url);

export function getColl(url, f = fetch) {
  if (!url) return Promise.resolve(null);
  const c = cache.get(url);
  if (c && Date.now() - c.t < TTL) return c.p;
  const p = f(url).then((r) => (r.status === 404 ? null : r.ok ? r.json() : Promise.reject(new Error(`HTTP ${r.status}`))));
  p.catch(() => cache.delete(url));
  cache.set(url, { t: Date.now(), p });
  while (cache.size > 30) cache.delete(cache.keys().next().value);
  return p;
}
