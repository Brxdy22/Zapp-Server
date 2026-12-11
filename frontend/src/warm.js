// dev136 title page pre-warm (pure, unit-tested in warm136.test.js). The title Play would start gets its quick
// probe a moment after the page settles: GET .../warm (the server skips a cached probe and anything while
// something plays, one at a time), so Play starts fast. Leaving the page aborts it (+ a tiny DELETE, for proxies
// that hide the abort); Play of that title keeps it running (the player's /info joins it on the server).
export const WARM_MS = 700;

let cur = null; // { key, url, ac, kept, done } of the warm in flight on this page load

export const warmUrl = (kind, id) => `/api/vod/${kind === 'episode' ? 'episodes' : 'movies'}/${id}/warm`;

const soon = (fn) => {
  const h = setTimeout(fn, 0);
  return () => clearTimeout(h);
};

function drop(w, f) {
  w.done = true;
  if (cur === w) cur = null;
  w.ac.abort();
  f(w.url, { method: 'DELETE', keepalive: true }).catch(() => {});
}

// Arm a pre-warm of kind:id: ms later, when the browser is idle, one request. Returns leave() for the page's
// cleanup: before the request nothing happens; in flight (and not kept by Play) it is cancelled.
export function warmTitle(kind, id, o = {}) {
  const { f = (...a) => fetch(...a), set = setTimeout, clear = clearTimeout, idle = soon, ms = WARM_MS } = o;
  const key = `${kind}:${id}`;
  let me = null;
  let stopIdle = () => {};
  const tm = set(() => {
    stopIdle = idle(() => {
      if (cur && cur.key !== key && !cur.kept && !cur.done) drop(cur, f); // one at a time: the new one replaces
      const w = (me = cur = { key, url: warmUrl(kind, id), ac: new AbortController(), kept: false, done: false });
      f(w.url, { signal: w.ac.signal })
        .catch(() => {})
        .finally(() => {
          w.done = true;
          if (cur === w) cur = null;
        });
    });
  }, ms);
  return () => {
    clear(tm);
    stopIdle();
    if (me && !me.done && !me.kept) drop(me, f);
  };
}

// Play of kind:id: its warm in flight runs on (the play reuses the probe and its session on the server)
export function warmKeep(kind, id) {
  if (cur && cur.key === `${kind}:${id}`) cur.kept = true;
}

export const warmNow = () => cur; // tests
