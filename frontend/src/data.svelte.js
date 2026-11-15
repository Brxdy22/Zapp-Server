import { loadPlayed } from './vod.svelte.js';
import { t } from './i18n.svelte.js';

// Shared channel list + favourites, loaded once per page load, plus Dispatcharr sync status.
// Big arrays are $state.raw: replaced whole, never mutated, so no deep
// proxies (every read of 300+ channel objects stays a plain property read).
class Data {
  channels = $state.raw([]);
  groups = $state.raw([]);
  favs = $state.raw([]);
  error = $state('');
  loaded = $state(false);
}
export const D = new Data();

let started = false;
export function loadData() {
  if (started) return;
  started = true;
  fetch('/api/channels')
    .then((r) => (r.ok ? r.json() : Promise.reject(r.status)))
    .then((d) => {
      D.channels = d.channels;
      D.groups = d.groups;
      D.error = '';
      D.loaded = true;
    })
    .catch(() => (D.error = t('guide.loadChannels')));
  fetch('/api/favourites')
    .then((r) => (r.ok ? r.json() : []))
    .then((f) => (D.favs = f))
    .catch(() => {});
}

/** After an outage: load again what failed (channels never arrived). */
export function reloadData() {
  if (!started || D.loaded) return;
  started = false;
  loadData();
}

export function isFav(id) {
  return D.favs.includes(id);
}

export function toggleFav(id) {
  const on = !isFav(id);
  D.favs = on ? [...D.favs, id] : D.favs.filter((x) => x !== id);
  fetch(`/api/favourites/${id}`, { method: on ? 'PUT' : 'DELETE' }).catch(() => {});
  // the server pushes to Dispatcharr 5 s after the last toggle: check back after that
  S.pending = true;
  clearTimeout(checkTimer);
  checkTimer = setTimeout(() => syncNow('GET'), 7000);
}

// Dispatcharr favourites sync (shared with AerioTV). All background: the star and the guide never wait on it.
class Sync {
  state = $state('idle'); // idle | syncing | ok | error | skipped | readonly | off
  error = $state('');
  lastOk = $state(0);
  pending = $state(false);
}
export const S = new Sync();
let rev = -1;
let prog = -1;
let lastPull = 0;
let checkTimer;
let busy = false;

async function syncNow(method = 'POST') {
  if (busy) return;
  busy = true;
  if (method === 'POST') lastPull = Date.now();
  try {
    const r = await fetch('/api/sync', { method });
    if (!r.ok) return;
    const st = await r.json();
    S.state = st.state;
    S.error = st.error;
    S.lastOk = st.lastOk;
    S.pending = st.pending;
    // sync changed the list (a TV starred something): refetch it
    if (st.rev !== rev && (rev !== -1 || st.rev > 0)) {
      const f = await fetch('/api/favourites');
      if (f.ok) D.favs = await f.json();
    }
    rev = st.rev;
    // AerioTV watch progress changed (read-only pull): fresh played marks
    if (st.prog !== prog && (prog !== -1 || st.prog > 0)) loadPlayed(true);
    prog = st.prog;
    // a push still waiting (debounce, retry): look again shortly
    if (st.pending && (st.state === 'ok' || st.state === 'syncing') && method === 'GET') {
      clearTimeout(checkTimer);
      checkTimer = setTimeout(() => syncNow('GET'), 5000);
    }
  } catch {
    // offline: next focus or interval tries again
  } finally {
    busy = false;
  }
}

let syncStarted = false;
export function startSync() {
  if (syncStarted) return;
  syncStarted = true;
  // pull on load, on focus after 5 min away, every 15 min while visible
  setTimeout(() => syncNow('POST'), 1500); // after the first paint and channel fetch
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible' && Date.now() - lastPull > 5 * 60e3) syncNow('POST');
  });
  setInterval(() => {
    if (document.visibilityState === 'visible') syncNow('POST');
  }, 15 * 60e3);
}

export const FAV = 'fav';
export function inGroup(c, group) {
  return group === null || (group === FAV ? D.favs.includes(c.id) : c.group_id === group);
}
