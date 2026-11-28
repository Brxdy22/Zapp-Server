// dev107 (P3): guide programmes parsed lazily, per row, once per guide load (memoized), instead of a copy +
// 2 Date.parse of every programme of every channel on each load (1500 channels x a day on a 1 GB TV stick).
// Only rows that render (or that the D-pad / details / search touch) are parsed. Pure (guideparse107.test.js).

/**
 * g: the guide body {start, end, channels: {cid: [{title, start, end}]}}; win: {s, e} (ms, slot aligned);
 * px: px per minute. Programmes outside g.start..g.end are dropped (the Today body comes in 5 min steps and is
 * trimmed to the minute by trimToday). Returns {get(cid) -> [cell] (same array per cid), all() -> {cid: [cell]}}.
 */
export function progParser(g, win, px, MIN = 60000) {
  const memo = new Map();
  const ch = g?.channels || {};
  const lo = g ? Date.parse(g.start) : NaN;
  const hi = g ? Date.parse(g.end) : NaN;
  function get(cid) {
    const k = String(cid);
    let out = memo.get(k);
    if (out) return out;
    out = [];
    const progs = win ? ch[k] : null;
    if (progs) {
      for (const p of progs) {
        const s = Date.parse(p.start);
        const e = Date.parse(p.end);
        if (e <= lo || s >= hi) continue; // outside the (trimmed) window
        const a = Math.max(s, win.s);
        const b = Math.min(e, win.e);
        out.push({ ...p, s, e, x: ((a - win.s) / MIN) * px, w: ((b - a) / MIN) * px, clip: s < win.s, j: out.length });
      }
    }
    memo.set(k, out);
    return out;
  }
  // every channel (programme title search builds its index once per load from this)
  function all() {
    const o = {};
    for (const k in ch) {
      const v = get(k);
      if (v.length) o[k] = v;
    }
    return o;
  }
  return { get, all };
}

const iso = (t) => new Date(t).toISOString().replace('.000Z', 'Z');

/**
 * The Today body (server: 5 min steps, now-1 h..now+hours+5 min) narrowed to this minute, as the per-minute
 * body was before dev107: start = minute - 1 h, end = minute + hours. A body that already sits inside that
 * (an older server, a day chunk) is returned as is. No copy of the channels.
 */
export function trimToday(g, now, hours, MIN = 60000) {
  if (!g || !g.start || !g.end) return g;
  const m = Math.floor(now / MIN) * MIN;
  const lo = m - 3600000;
  const hi = m + hours * 3600000;
  const s = Date.parse(g.start);
  const e = Date.parse(g.end);
  if (!(s < lo || e > hi) || lo >= e || hi <= s) return g;
  return { ...g, start: iso(Math.max(s, lo)), end: iso(Math.min(e, hi)) };
}

/**
 * dev107: TV sticky-title edge (Guide .prog.stk): scrollLeft rounded up to just under the next whole minute
 * (px per minute). Cells start / end on whole minutes, so `x < edge && x + w > edge` picks the same cells as
 * the raw scrollLeft, but the edge (and every visible cell's class check) only changes once per minute of
 * scroll, not per pixel.
 */
export const stickX = (left, px) => (Math.floor(left / px) + 1) * px - 0.5;
