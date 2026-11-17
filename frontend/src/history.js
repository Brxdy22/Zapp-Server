// My Zapp > History helpers (pure; node --test history.test.js). The page is History.svelte (lazy chunk).
// Rows come from GET /api/history?page= (50 per page, newest first, one row per movie / episode):
// { kind: 'movie'|'episode', id, sid?, at (s), f (watched share, 1 = finished), name, sub?, poster? }.

export const PAGE = 50;

const pad = (n) => String(n).padStart(2, '0');
/** Local calendar day of a time in seconds: 'YYYY-MM-DD'. */
export function dayKey(sec) {
  const d = new Date(sec * 1000);
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

/** Rows (newest first) -> [{ key, rel, at, rows }] per local day; rel 0 = today, 1 = yesterday, else null. */
export function groupDays(rows, nowSec) {
  const today = dayKey(nowSec);
  const yday = dayKey(nowSec - 86400);
  const out = [];
  let cur = null;
  for (const r of rows || []) {
    const k = dayKey(r.at);
    if (!cur || cur.key !== k) out.push((cur = { key: k, rel: k === today ? 0 : k === yday ? 1 : null, at: r.at, rows: [] }));
    cur.rows.push(r);
  }
  return out;
}

/** Where a row opens: the movie page, the series page of an episode (else the episode plays). */
export const rowHref = (r) =>
  r.kind === 'movie' ? `#/vod/movie/${r.id}` : r.sid ? `#/vod/series/${r.sid}` : `#/vod/episode/${r.id}/play`;

/** Watched share -> { done, pct } (pct 0..100, whole numbers). */
export function shareOf(f) {
  const v = Number.isFinite(f) ? Math.min(1, Math.max(0, f)) : 0;
  return { done: v >= 1, pct: Math.round(v * 100) };
}

export const rowKey = (r) => `${r.kind}:${r.id}`;

/** Page data without one row (optimistic Remove): new object, total - 1. */
export function dropRow(d, kind, id) {
  if (!d) return d;
  const rows = d.rows.filter((r) => !(r.kind === kind && r.id === id));
  return rows.length === d.rows.length ? d : { ...d, rows, total: Math.max(0, d.total - 1) };
}

/** Row index to focus after row i of n went (the next one, else the one before); -1 when none is left. */
export const focusAfter = (n, i) => (n <= 1 ? -1 : Math.min(i, n - 2));
