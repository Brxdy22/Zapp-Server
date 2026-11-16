import { loadPlayed } from './vod.svelte.js';
import { t } from './i18n.svelte.js';

// Shared channel list + favourites, loaded once per page load, plus Dispatcharr sync status.
// Big arrays are $state.raw: replaced whole, never mutated, so no deep
// proxies (every read of 300+ channel objects stays a plain property read).
class Data {
  gen = $state(0); // bumps when Dispatcharr's channels / EPG changed (dwatch rev): the guide reloads
  channels = $state.raw([]);
  groups = $state.raw([]);
  favs = $state.raw([]);
  error = $state('');
  loaded = $state(false);
}
export const D = new Data();

let started = false;
function loadChannels() {
  return fetch('/api/channels')
    .then((r) => (r.ok ? r.json() : Promise.reject(r.status)))
    .then((d) => {
      D.channels = d.channels;
      D.groups = d.groups;
      D.error = '';
      D.loaded = true;
    });
}
export function loadData() {
  if (started) return;
  started = true;
  loadChannels().catch(() => (D.error = t('guide.loadChannels')));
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

/** Channels list again (an unhide: the server's per-profile list brings it back). */
export const reloadChannels = () => loadChannels().catch(() => {});

/**
 * Hide a channel ("channel") or a whole group ("group") for this profile: gone from the list at once (guide,
 * rails, search, recents, CH+/-, multiview all read D.channels), server mark after. Resolves 'ok', 'all' (the
 * server refused: it would hide every channel; nothing changed) or 'error'.
 */
export async function hide(kind, id) {
  const before = [D.channels, D.groups];
  const ch = D.channels.filter((c) => (kind === 'channel' ? c.id !== id : c.group_id !== id));
  if (!ch.length) return 'all';
  const used = new Set(ch.map((c) => c.group_id));
  D.channels = ch;
  D.groups = D.groups.filter((g) => used.has(g.id));
  try {
    const r = await fetch(`/api/hidden/${kind}/${id}`, { method: 'PUT' });
    if (r.ok) return 'ok';
    [D.channels, D.groups] = before;
    return r.status === 409 ? 'all' : 'error';
  } catch {
    [D.channels, D.groups] = before;
    return 'error';
  }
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
  // Dispatcharr change watch (server dwatch.py): mode auto | 1 | 5 | 15 | 60 (min) | off, state ok | error |
  // idle | off, ok = last good check (epoch s), changed = last change pulled in, error text
  dw = $state.raw({ mode: 'auto', state: 'idle', ok: 0, changed: 0, error: '', rev: -1, every: 5 });
  busy = $state(false); // a click / Settings "Sync now" runs
}
export const S = new Sync();
let dwRev = -1;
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
    if (st.dw) applyDw(st.dw);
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

/** Status from the server's change watch: Dispatcharr's channels / EPG changed -> fresh list + guide */
function applyDw(dw) {
  S.dw = dw;
  if (dwRev !== -1 && dw.rev !== dwRev) {
    if (started) loadChannels().catch(() => {});
    D.gen++;
  }
  dwRev = dw.rev;
  poll();
}

/** "Sync now" (indicator click, Settings): favourites pull + a Dispatcharr change check, at once */
export async function syncClick() {
  if (S.busy) return;
  S.busy = true;
  lastPull = 0;
  try {
    await syncNow('POST');
  } finally {
    S.busy = false;
  }
}

/** Settings > Dispatcharr sync: how often the server looks for changes. false when refused. */
export async function setSyncMode(mode) {
  try {
    const r = await fetch('/api/sync/mode', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ mode }) });
    if (!r.ok) return false;
    const st = await r.json();
    if (st.dw) applyDw(st.dw);
    return true;
  } catch {
    return false;
  }
}

// Status poll while the tab is visible: the server's watch does the Dispatcharr calls (one loop for every
// viewer); this only reads its in-memory status (tiny, no Dispatcharr call). Auto mode: every 5 s, so a change
// on Dispatcharr shows within ~10 s; a fixed interval: once a minute (the label's "n min ago"); off: none.
let pollT = 0;
let pollEvery = 0;
function poll() {
  const every = S.dw.mode === 'off' ? 0 : S.dw.mode === 'auto' ? 5e3 : 60e3;
  if (every === pollEvery && (pollT || !every)) return;
  pollEvery = every;
  clearInterval(pollT);
  pollT = every ? setInterval(() => document.visibilityState === 'visible' && syncNow('GET'), every) : 0;
}

let syncStarted = false;
export function startSync() {
  if (syncStarted) return;
  syncStarted = true;
  // pull on load and on focus after 5 min away; the status poll (poll) keeps it fresh while visible
  setTimeout(() => syncNow('POST'), 1500); // after the first paint and channel fetch
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState !== 'visible') return;
    if (Date.now() - lastPull > 5 * 60e3) syncNow('POST');
    else syncNow('GET');
  });
}

export const FAV = 'fav';
export function inGroup(c, group) {
  return group === null || (group === FAV ? D.favs.includes(c.id) : c.group_id === group);
}
