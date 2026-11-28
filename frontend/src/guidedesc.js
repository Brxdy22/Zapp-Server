// dev107 (P3): programme descriptions, fetched on select (the guide grid body carries none any more).
// One small request per channel and guide data set (/api/guide/desc: all that channel's descriptions), kept in a
// bounded cache, so moving along a row costs nothing. Pure apart from `fetch` (guidedesc107.test.js).
export const DESC_CAP = 1500; // programmes kept (strings <= 400 chars)

export function descStore(get = (u) => fetch(u).then((r) => (r.ok ? r.json() : Promise.reject(r.status))), cap = DESC_CAP) {
  const m = new Map(); // `${cid}|${start}` -> text ('' = asked, none)
  const fly = new Map(); // cid -> promise
  const put = (k, v) => {
    m.delete(k);
    m.set(k, v);
    if (m.size > cap) m.delete(m.keys().next().value);
  };
  /** cached text, '' (none) or undefined (not asked yet). */
  const peek = (cid, start) => m.get(`${cid}|${start}`);
  /** The text for programme start on channel cid; row: that row's programmes (missing ones marked none). */
  function load(cid, start, row = []) {
    const k = `${cid}|${start}`;
    const hit = m.get(k);
    if (hit !== undefined) return Promise.resolve(hit);
    let p = fly.get(cid); // one request per channel in flight: the answer has the whole row
    if (p) return p.then(() => (m.get(k) !== undefined ? m.get(k) : load(cid, start, row)));
    p = get(`/api/guide/desc?ch=${encodeURIComponent(cid)}&at=${encodeURIComponent(start)}`)
      .then((r) => {
        const d = (r && r.d) || {};
        for (const q of row) if (q && q.start && !q.none) put(`${cid}|${q.start}`, typeof d[q.start] === 'string' ? d[q.start] : '');
        put(k, typeof d[start] === 'string' ? d[start] : '');
        return m.get(k);
      })
      .catch(() => '') // offline / old server: no text, asked again next time
      .finally(() => fly.delete(cid));
    fly.set(cid, p);
    return p;
  }
  return { peek, load, clear: () => m.clear(), size: () => m.size };
}
