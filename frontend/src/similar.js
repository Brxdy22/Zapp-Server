// Title page "More like this" row helpers (pure, unit tested in similar.test.js).

// Shelf id of a title's row: similar:<movie|series>:<id> (GET /api/vod/shelf?id=)
export const simId = (kind, id) => `similar:${kind === 'series' ? 'series' : 'movie'}:${id}`;

// Shelf card -> the Title page seed ({id, name, year, rating, poster}): the next page renders its name and
// poster at once. Title wants the poster as a Dispatcharr logo id; a TMDB poster URL is left to the details.
export function seedOf(c) {
  const m = /^\/api\/vod\/poster\/(\d+)$/.exec(c?.poster || '');
  return { id: c?.id, name: c?.name || '', year: c?.year ?? null, rating: c?.rating ?? null, poster: m ? +m[1] : null };
}

// Run fn when the browser is idle (after the page painted), else after a short delay. Returns a cancel function.
export function whenIdle(fn, timeout = 1500) {
  if (typeof requestIdleCallback === 'function') {
    const h = requestIdleCallback(fn, { timeout });
    return () => cancelIdleCallback(h);
  }
  const h = setTimeout(fn, 300);
  return () => clearTimeout(h);
}
