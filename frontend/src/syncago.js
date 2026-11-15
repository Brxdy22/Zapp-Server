// Sync indicator label (SyncDot.svelte): how long ago Zapp last matched Dispatcharr. Pure, tested.
// -> { key } for t('sync.<key>') with { n } when it counts minutes / hours; key 'at' = show the clock time.
export function syncAgo(ms, now) {
  const s = Math.max(0, (now - ms) / 1000);
  if (s < 60) return { key: 'sync.ago_now' };
  const m = Math.floor(s / 60);
  if (m < 60) return { key: 'sync.ago_min', n: m };
  if (m < 6 * 60) return { key: 'sync.ago_h', n: Math.floor(m / 60) };
  return { key: 'at' };
}
