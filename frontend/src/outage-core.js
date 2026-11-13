// Pure helpers for the outage banner (outage.svelte.js). No DOM, no state: unit tested.

/** A same-origin /api/ call (string, URL or Request), but never /api/health itself. */
export function isApi(input) {
  const u = typeof input === 'string' ? input : input?.url ?? String(input ?? '');
  const i = u.indexOf('/api/');
  if (i < 0 || u.startsWith('/api/health', i)) return false;
  return i === 0 || u.startsWith(location.origin + '/');
}

/** A response that may mean "server or Dispatcharr down" (worth a health check). */
export const suspect = (status) => status === 502 || status === 503 || status === 504;

/** /api/health result -> banner kind. null = no answer (network error, proxy error page, non-JSON). */
export function classify(h) {
  if (!h || h.ok !== true) return 'server';
  return h.upstream === 'down' ? 'upstream' : '';
}
