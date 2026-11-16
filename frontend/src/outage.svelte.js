import { classify, isApi, suspect } from './outage-core.js';

// Outage banner: "Zapp server not reachable" / "Dispatcharr not reachable". Costs nothing while all is
// well: it only watches fetch() results (no request of its own). A network error or a 502/503/504 from
// an /api/ call triggers one /api/health check (at most every 5 s); the banner shows only when that
// check confirms the outage, then health is polled every 10 s (paused while the tab is hidden) until
// it clears. Open without a login session, so the sign-in page never hides it.
export const O = $state({ kind: '', since: 0 }); // kind '' | 'server' | 'upstream'; since: ms the outage was first seen

let f0 = null; // the unwrapped fetch: health checks never feed back into the watcher
let last = 0;
let timer = 0;
let busy = false;
let onUp = null;

async function check() {
  if (busy) return;
  busy = true;
  last = Date.now();
  let h = null;
  try {
    const r = await f0('/api/health', { cache: 'no-store', signal: AbortSignal.timeout(5000) });
    h = r.ok ? await r.json() : null;
  } catch {}
  busy = false;
  const was = O.kind;
  O.kind = classify(h);
  if (!O.kind) O.since = 0;
  else if (!was) O.since = Date.now();
  clearTimeout(timer);
  if (O.kind) timer = setTimeout(tick, 10000);
  else if (was) onUp?.();
}

function tick() {
  if (!document.hidden) check();
  // hidden: visibilitychange runs check() when the tab comes back
}

function hit() {
  if (!O.kind && Date.now() - last > 5000) check();
}

/** Install once before mount. up(): called when an outage clears (reload what failed). */
export function watchOutage(up) {
  if (f0) return;
  onUp = up;
  f0 = window.fetch.bind(window);
  const inner = window.fetch;
  window.fetch = (input, init) => {
    const p = inner(input, init);
    if (!isApi(input)) return p;
    return p.then(
      (r) => (suspect(r.status) && hit(), r),
      (e) => {
        if (e?.name !== 'AbortError') hit();
        throw e;
      },
    );
  };
  addEventListener('online', () => O.kind && check());
  addEventListener('offline', () => hit());
  document.addEventListener('visibilitychange', () => !document.hidden && O.kind && check());
}

/** Banner "Retry now" button. */
export const recheck = () => check();
