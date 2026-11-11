// Watch later (local list, /api/vod/watchlater, never synced). The saved id set is fetched once, on
// first use (title page / hover preview open), never on app load. Toggles are optimistic: the set
// flips at once, requests for one title run in order, a failed one flips back. LT.gen bumps after
// each server change so the Catalog `later` row (Shelf.svelte) refetches without a page reload.
let ids = $state.raw(new Set()); // 'kind:id'
let ready = $state(false);
let gen = $state(0);
let loading = null;
const pend = new Map(); // toggles made before the set arrived: key -> on
const chain = new Map(); // key -> last request promise (keeps PUT/DELETE order per title)
const ver = new Map(); // key -> toggle count (a failure only reverts its own latest toggle)

export const LT = {
  get ready() {
    return ready;
  },
  get gen() {
    return gen;
  },
  has: (kind, id) => ids.has(`${kind}:${id}`),
};

export function loadLater() {
  if (loading) return loading;
  loading = fetch('/api/vod/watchlater/ids')
    .then((r) => (r.ok ? r.json() : Promise.reject(r.status)))
    .then((j) => {
      const s = new Set();
      for (const k of ['movie', 'series']) for (const i of j[k] || []) s.add(`${k}:${i}`);
      for (const [k, on] of pend) on ? s.add(k) : s.delete(k);
      pend.clear();
      ids = s;
      ready = true;
    })
    .catch(() => {
      loading = null; // next use retries
    });
  return loading;
}

function set(k, on) {
  if (ids.has(k) === on) return;
  const s = new Set(ids);
  on ? s.add(k) : s.delete(k);
  ids = s;
  if (!ready) pend.set(k, on);
}

/** Flip one movie / series in Watch later (optimistic). */
export function toggleLater(kind, id) {
  const k = `${kind}:${id}`;
  const on = !ids.has(k);
  set(k, on);
  const v = (ver.get(k) || 0) + 1;
  ver.set(k, v);
  const p = (chain.get(k) || Promise.resolve())
    .then(() => fetch(`/api/vod/watchlater/${kind}/${id}`, { method: on ? 'PUT' : 'DELETE' }))
    .then((r) => {
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      gen++;
    })
    .catch(() => ver.get(k) === v && set(k, !on));
  chain.set(k, p);
  p.finally(() => chain.get(k) === p && chain.delete(k));
  return on;
}
