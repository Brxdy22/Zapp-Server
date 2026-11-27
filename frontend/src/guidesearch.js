// dev93: Guide search by programme title, client side over the guide window already loaded (no request per key).
// The index is built once per guide load, lazily on the first search of 2+ characters: one fold (searchq.foldName,
// apostrophe / accent / case free) per distinct title, so the per-key work is one substring scan over the distinct
// titles (1500 channels x a day: a few thousand), then the hits are sorted by start time. Pure (guidesearch93.test.js).
export const PQ_MIN = 2; // shorter queries: channel name / number only
export const PQ_WAIT = 150; // ms debounce of the programme search (the channel filter stays instant)
export const PQ_MAX = 40; // hits shown

/** parsed: {cid: [{title, s, e, ...}]} -> {titles: [folded], refs: [[cid, prog], ...] per title}. */
export function progIndex(parsed, fold) {
  const raw = new Map(); // title as sent -> index (a repeat costs one lookup, no fold)
  const at = new Map(); // folded title -> index
  const titles = [];
  const refs = [];
  for (const cid in parsed) {
    for (const p of parsed[cid]) {
      if (!p || p.none || !p.title) continue;
      let i = raw.get(p.title);
      if (i === undefined) {
        const f = fold(p.title);
        if (!f) continue;
        i = at.get(f);
        if (i === undefined) {
          at.set(f, (i = titles.length));
          titles.push(f);
          refs.push([]);
        }
        raw.set(p.title, i);
      }
      refs[i].push([cid, p]);
    }
  }
  return { titles, refs };
}

const before = (a, b) => a.p.s - b.p.s || (a.cid < b.cid ? -1 : a.cid > b.cid ? 1 : 0);

/**
 * Hits of the folded query q: {hits: [{cid, p}] (not ended at `now`, by start, at most max), chans: Set of cids
 * with any hit}. null for a query under PQ_MIN.
 */
export function progSearch(idx, q, now, max = PQ_MAX) {
  if (!idx || !q || q.length < PQ_MIN) return null;
  const top = []; // the first `max` by start, kept sorted (a common word: most hits fail one compare)
  const chans = new Set();
  let total = 0;
  const { titles, refs } = idx;
  for (let i = 0; i < titles.length; i++) {
    if (!titles[i].includes(q)) continue;
    for (const [cid, p] of refs[i]) {
      if (p.e <= now) continue;
      total++;
      chans.add(cid);
      const h = { cid, p };
      if (top.length === max && before(h, top[max - 1]) >= 0) continue;
      let lo = 0;
      let hi = top.length;
      while (lo < hi) {
        const m = (lo + hi) >> 1;
        if (before(top[m], h) <= 0) lo = m + 1;
        else hi = m;
      }
      top.splice(lo, 0, h);
      if (top.length > max) top.pop();
    }
  }
  return { hits: top, chans, total };
}
