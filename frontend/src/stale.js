// After a deploy an open tab still runs the old build: its lazy chunks are gone from the server, so
// import() fails and that part of the page (a title page, the Source button...) silently never shows.
// Reload once to pick up the new build; the guard stops a loop if the chunk is broken for real.
const RX = /dynamically imported module|Importing a module script failed|error loading dynamically imported|Failed to load module script|Unable to preload CSS/i;
export const isChunkError = (e) => RX.test(String(e?.message ?? e ?? ''));

const KEY = 'zapp-chunk-reload';
const GAP = 30000;
// now: ms; store: sessionStorage-like (may throw). True = reload now.
export function shouldReload(now, store) {
  try {
    const t = Number(store.getItem(KEY)) || 0;
    if (now - t < GAP) return false;
    store.setItem(KEY, String(now));
  } catch {
    return false; // no storage: no guard, so no automatic reload
  }
  return true;
}

export function watchChunks(w = window) {
  const go = () => {
    let s;
    try {
      s = w.sessionStorage;
    } catch {}
    if (s && shouldReload(Date.now(), s)) w.location.reload();
  };
  w.addEventListener('vite:preloadError', (e) => (e.preventDefault(), go()));
  w.addEventListener('unhandledrejection', (e) => isChunkError(e.reason) && go());
}
