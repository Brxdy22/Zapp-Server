// Local title lists (never synced): Watch later (/api/vod/watchlater) and Liked (/api/vod/liked, see
// liked.svelte.js). The saved id set is fetched once, on first use (title page open),
// never on app load. Toggles are optimistic: the set flips at once, requests for one title run in order,
// a failed one flips back. .gen bumps after each server change so the matching Shelf row (id "later" /
// "liked") refetches without a page reload.
import { untrack } from 'svelte';
import { VG } from './vod.svelte.js';

export function titleList(base) {
  let ids = $state.raw(new Set()); // 'kind:id'
  let ready = $state(false);
  let gen = $state(0);
  let loading = null;
  const pend = new Map(); // toggles made before the set arrived: key -> on
  const chain = new Map(); // key -> last request promise (keeps PUT/DELETE order per title)
  const ver = new Map(); // key -> toggle count (a failure only reverts its own latest toggle)

  const store = {
    get ready() {
      return ready;
    },
    get gen() {
      return gen;
    },
    has: (kind, id) => ids.has(`${kind}:${id}`),
  };

  function load() {
    if (loading) return loading;
    loading = fetch(`${base}/ids`)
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

  /** Flip one movie / series in the list (optimistic). */
  function toggle(kind, id) {
    const k = `${kind}:${id}`;
    const on = !ids.has(k);
    set(k, on);
    const v = (ver.get(k) || 0) + 1;
    ver.set(k, v);
    const p = (chain.get(k) || Promise.resolve())
      .then(() => fetch(`${base}/${kind}/${id}`, { method: on ? 'PUT' : 'DELETE' }))
      .then((r) => {
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        gen++;
      })
      .catch(() => ver.get(k) === v && set(k, !on));
    chain.set(k, p);
    p.finally(() => chain.get(k) === p && chain.delete(k));
    return on;
  }

  // dev76: the server moved saved titles to new ids (VG.mv): a set already fetched comes again, rows refetch
  function reload() {
    if (!ready && !loading) return; // never used yet: the first use reads the new ids
    loading = null;
    load().then(() => gen++);
  }
  $effect.root(() => {
    let mv = VG.mv;
    $effect(() => {
      const m = VG.mv;
      if (m !== mv) untrack(reload);
      mv = m;
    });
  });

  return { store, load, toggle };
}

const later = titleList('/api/vod/watchlater');
export const LT = later.store;
export const loadLater = later.load;
export const toggleLater = later.toggle;
