import { loadPlayed, VG } from './vod.svelte.js';
import { t } from './i18n.svelte.js';
import { toggled } from './chancoll.js';
import { remSync } from './reminders.svelte.js';
import { spSync, spQuery, spMode } from './spstate.svelte.js';

// Shared channel list + favourites, loaded once per page load, plus Dispatcharr sync status.
// Big arrays are $state.raw: replaced whole, never mutated, so no deep
// proxies (every read of 300+ channel objects stays a plain property read).
class Data {
  gen = $state(0); // bumps when Dispatcharr's channels / EPG changed (dwatch rev): the guide reloads
  channels = $state.raw([]);
  groups = $state.raw([]);
  favs = $state.raw([]);
  colls = $state.raw([]); // channel collections of the profile: [{ id, name, uuids, gone }] (chancoll.js)
  collsOk = $state(false);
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
  loadColls();
}

/** The profile's channel collections (tiny; parallel to the channel list, never in the way of first paint). */
export function loadColls() {
  return fetch('/api/chancolls')
    .then((r) => (r.ok ? r.json() : Promise.reject(r.status)))
    .then((d) => {
      D.colls = d.colls || [];
      D.collsOk = true;
    })
    .catch(() => {});
}

const jsonReq = (method, body) => ({ method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
const why = async (r) => {
  try {
    return (await r.json()).reason || 'error';
  } catch {
    return 'error';
  }
};

/** Channel uuid in / out of collection id: at once in the list, server after (undone when refused).
 * Resolves 'ok' or the refusal: 'kid' (outside a kid profile's groups), 'full', 'channel', 'error'. */
export async function collSet(id, uuid, on) {
  const before = D.colls;
  D.colls = toggled(D.colls, id, uuid, on);
  if (D.colls === before) return 'ok';
  try {
    const r = await fetch(`/api/chancolls/${id}/ch/${encodeURIComponent(uuid)}`, { method: on ? 'PUT' : 'DELETE' });
    if (r.ok) return 'ok';
    D.colls = before;
    return await why(r);
  } catch {
    D.colls = before;
    return 'error';
  }
}

/** New collection. Resolves { id } or { err: 'exists' | 'limit' | 'name' | 'error' }. */
export async function collCreate(name) {
  try {
    const r = await fetch('/api/chancolls', jsonReq('POST', { name }));
    if (!r.ok) return { err: await why(r) };
    const c = await r.json();
    D.colls = [...D.colls, { id: c.id, name: c.name, uuids: [], gone: 0 }];
    return { id: c.id };
  } catch {
    return { err: 'error' };
  }
}

export async function collRename(id, name) {
  try {
    const r = await fetch(`/api/chancolls/${id}`, jsonReq('PATCH', { name }));
    if (!r.ok) return await why(r);
    const c = await r.json();
    D.colls = D.colls.map((x) => (x.id === id ? { ...x, name: c.name } : x));
    return 'ok';
  } catch {
    return 'error';
  }
}

export async function collDelete(id) {
  try {
    const r = await fetch(`/api/chancolls/${id}`, { method: 'DELETE' });
    if (!r.ok && r.status !== 404) return 'error';
    D.colls = D.colls.filter((x) => x.id !== id);
    return 'ok';
  } catch {
    return 'error';
  }
}

/** New order (the whole list, already moved): at once, server after. */
export async function collOrder(list) {
  const before = D.colls;
  D.colls = list;
  try {
    const r = await fetch('/api/chancolls/order', jsonReq('PUT', { ids: list.map((c) => c.id) }));
    if (r.ok) return 'ok';
  } catch {
    // below
  }
  D.colls = before;
  return 'error';
}

/** After an outage: load again what failed (channels never arrived). */
export function reloadData() {
  if (!started || D.loaded) return;
  started = false;
  loadData();
}

/** Channels list again (an unhide: the server's per-profile list brings it back). */
export const reloadChannels = () => (loadColls(), loadChannels().catch(() => {}));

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
  rep = $state(0); // dev139: open "Report a problem" count (server sends 'rep' to admin web sessions only)
}
export const S = new Sync();
let dwRev = -1;
let rev = -1;
let prog = -1;
let lastPull = 0;
let checkTimer;
let busy = false;
let postNo = false; // POST /api/sync refused (kid profile: read only): status via GET from then on

async function syncNow(method = 'POST') {
  if (busy) return;
  busy = true;
  if (method === 'POST') lastPull = Date.now();
  if (postNo) method = 'GET';
  try {
    // dev140: GET poll asks '?sp=1' only while a sports surface is open and the tab visible (server lease)
    let r = await fetch(method === 'GET' ? spQuery() : '/api/sync', { method });
    if (r.status === 403 && method === 'POST') {
      // a kid profile may only read the status: fall back to GET so applyDw -> poll() still starts
      postNo = true;
      method = 'GET';
      r = await fetch(spQuery(), { method });
    }
    if (!r.ok) return;
    const st = await r.json();
    S.state = st.state;
    S.error = st.error;
    S.lastOk = st.lastOk;
    S.pending = st.pending;
    S.rep = st.rep > 0 ? Math.floor(st.rep) : 0; // dev139: open reports (admin web only, key absent else); rides this poll
    if (st.dw) applyDw(st.dw);
    if (st.ask) dispatchEvent(new CustomEvent('zappask', { detail: st.ask })); // slot ask up (dvr.svelte.js)
    // dev140: scores rev (absent from the GET poll = no live event: chips / Live now gone, nothing fetched)
    if (method === 'GET' || st.sp != null) spSync(st.sp);
    // sync changed the list (a TV starred something): refetch it
    if (st.rev !== rev && (rev !== -1 || st.rev > 0)) {
      const f = await fetch('/api/favourites');
      if (f.ok) D.favs = await f.json();
    }
    rev = st.rev;
    // AerioTV watch progress changed (read-only pull): fresh played marks
    if (st.prog !== prog && (prog !== -1 || st.prog > 0)) loadPlayed(true);
    prog = st.prog;
    remSync(st.rem); // reminders changed by a Dispatcharr pull (AerioTV / another Zapp device)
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

// VOD index builds / id moves seen in the status (dw.vod.rev / .mv; -1 = not seen yet, the first one is the base)
let vRev = -1;
let vMv = -1;
function vodGen(v) {
  if (!v || v.rev == null) return;
  if (vRev !== -1 && v.rev !== vRev) VG.n++;
  if (vMv !== -1 && v.mv !== vMv) {
    VG.mv++;
    loadPlayed(true);
  }
  vRev = v.rev;
  vMv = v.mv ?? 0;
  // dev77: lastEp keys of ids Dispatcharr made again follow (one POST only when ids moved since this browser's
  // last look and it holds lastEp keys; else nothing)
  if (v.mvat && v.mvat !== mvSeen) {
    mvSeen = v.mvat;
    let seen = 0;
    try {
      seen = +(localStorage.getItem('zapp.remap.at') || 0); // syncfix.SEEN
    } catch {}
    if (!(seen >= v.mvat)) // lazy chunk: only when ids moved since this browser's last look
      import('./syncfix.js').then((m) => m.remapLastEp(v.mvat, localStorage, postJson)).catch(() => {});
  }
}
let mvSeen = 0;
const postJson = (u, b) =>
  fetch(u, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(b) })
    .then((r) => (r.ok ? r.json() : null))
    .catch(() => null);

/** Status from the server's change watch: Dispatcharr's channels / EPG changed -> fresh list + guide */
function applyDw(dw) {
  S.dw = dw;
  vodGen(dw.vod);
  if (dwRev !== -1 && dw.rev !== dwRev) {
    if (started) {
      loadChannels().catch(() => {});
      loadColls(); // a channel back on Dispatcharr: back in its collections
    }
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
  spMode(S.dw.mode); // dev140: not the 5 s auto poll -> the sports store polls /now itself while a surface is open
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
