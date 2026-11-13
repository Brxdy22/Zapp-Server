// Pure service worker decisions (inlined into dist/sw.js by vite.config.js, tested with node --test).
// Keep tiny: runs on every request the page makes.
export const PREFIX = 'zapp-shell-';

// req: { method, url, mode, range }; scope: registration scope URL; pre: Set of precached absolute URLs.
// Returns 'network' (navigation: network-first, cached index fallback), 'cache' (cache-first) or null (not ours).
export function route(req, scope, pre) {
  if (req.method !== 'GET' || req.range) return null;
  const u = new URL(req.url);
  const s = new URL(scope);
  if (u.origin !== s.origin || !u.pathname.startsWith(s.pathname)) return null;
  if (u.pathname.includes('/api/')) return null;
  if (req.mode === 'navigate') return 'network';
  const href = u.origin + u.pathname;
  if (pre.has(href) && !u.search) return 'cache';
  const rel = u.pathname.slice(s.pathname.length);
  if (rel.startsWith('assets/') && /\.(js|css|woff2?)$/.test(rel)) return 'cache';
  return null;
}

// Store a cache-first answer? Only a real file: never an error, never HTML (an old server answering a
// missing chunk with the app page would otherwise be kept as that chunk for good).
export function keep(ok, type) {
  return !!ok && !/^text\/html/i.test(type || '');
}

// Caches from older builds to delete on activate.
export function oldCaches(keys, current) {
  return keys.filter((k) => k.startsWith(PREFIX) && k !== current);
}
