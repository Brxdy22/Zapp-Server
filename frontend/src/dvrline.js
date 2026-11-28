// Server tab DVR line (Dashboard.svelte): "DVR: N recordings, X GB free". Pure, tested.
// Fetched at most every DVR_EVERY ms, riding the existing /api/stats sampler (no timer of its own).
export const DVR_EVERY = 30000;

export function dvrDue(last, now) {
  return !last || now - last >= DVR_EVERY;
}

// /api/dvr/status body -> { count, gb, low } for t('dash.dvr'), or null when unusable (old server, kid 403, junk).
// dev104: low = free space below the dvrWarnFreeGb setting (the line gets a warning mark).
export function dvrLine(d) {
  if (!d || typeof d !== 'object' || !Number.isFinite(d.count)) return null;
  const gb = Number.isFinite(d.free_gb) ? (d.free_gb >= 100 ? Math.round(d.free_gb) : d.free_gb.toFixed(1)) : '–';
  return { count: d.count, gb: String(gb), low: d.low === true };
}
