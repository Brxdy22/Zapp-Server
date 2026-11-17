// TV reminder banner keys (pure; RemindToast.svelte, lazy chunk only: kept out of the main bundle).
/**
 * TV reminder banner keys (RemindToast.svelte), focus on banner button i of n: arrows move between the buttons
 * (kept inside, ends stay), OK presses, Back / Escape dismisses that banner. -> { go: index } | { ok } | { close }
 * | null (not a banner key: it goes on to the page).
 */
export function bannerKey(key, i, n) {
  if (!n) return null;
  if (key === 'ArrowLeft' || key === 'ArrowUp') return { go: Math.max(0, i - 1) };
  if (key === 'ArrowRight' || key === 'ArrowDown') return { go: i < 0 ? 0 : Math.min(n - 1, i + 1) };
  if (key === 'Enter') return { ok: true };
  if (key === 'Escape' || key === 'GoBack' || key === 'BrowserBack') return { close: true };
  return null;
}
