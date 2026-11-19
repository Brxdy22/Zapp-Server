// "Still trying" note: the source line from GET /api/live/<id>/source ({ n, m }), or null when there is nothing
// worth showing (one source only, not running yet, bad answer). Pure (node --test).
export function srcOf(d) {
  const n = d?.n;
  const m = d?.m;
  return Number.isInteger(n) && Number.isInteger(m) && m > 1 && n >= 1 && n <= m ? { n, m } : null;
}
/** Same line already shown: keep the old object (no re-render). */
export const sameSrc = (a, b) => (a == null ? b == null : b != null && a.n === b.n && a.m === b.m);
