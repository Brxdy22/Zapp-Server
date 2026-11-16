// Shared by row components (RecentRow.svelte) on web and TV; pure, tested in tvnav-core.test.js.
/**
 * Chip / tile row keys (RecentRow.svelte...): the index Left / Right / Home / End move to inside a row of n, or -1
 * when the key is not the row's (Up / Down) or the row edge is hit, so the key is not used and tvnav moves on
 * (Left at the first chip -> the rail, like every other row).
 */
export function rowStep(key, i, n) {
  if (!n) return -1;
  const j = key === 'ArrowRight' ? i + 1 : key === 'ArrowLeft' ? i - 1 : key === 'Home' ? 0 : key === 'End' ? n - 1 : -1;
  if (key !== 'Home' && key !== 'End' && (j < 0 || j >= n)) return -1;
  return j === i ? -1 : j;
}
