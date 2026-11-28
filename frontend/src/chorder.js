// dev110 (F2): channel order inside Favourites / a collection (custom, per profile: prefs chanOrder, server
// profiles.py) and the "Last watched" sort. Pure (chorder.test.js); the Live guide, the TV channel list
// (chanlist.js) and Settings (ChanCollSettings.svelte) share it. No order stored = the default order, unchanged.
// Keys: 'fav' and 'n:<collection name, lower case>' (names survive a state export / import, ids do not).
// Stale uuids (channels gone from the list) stay in the stored array, so a returning channel keeps its place.
import { isColl } from './chancoll.js';

export const FAV = 'fav'; // = data.svelte.js FAV
export const SORTS = ['num', 'last'];
export const SEEN_MAX = 300; // channels remembered for "Last watched"

/** Stored key of a guide group (FAV / 'c:<id>'), or null (All, plain groups: no custom order). */
export function orderKey(g, colls) {
  if (g === FAV) return FAV;
  if (!isColl(g)) return null;
  const c = (colls || []).find((x) => 'c:' + x.id === g);
  return c ? 'n:' + c.name.toLowerCase() : null;
}

/** list (channel objects, default order) in the stored uuid order; channels not in it follow in default order. */
export function applyOrder(list, ord) {
  if (!ord?.length || !list?.length) return list;
  const at = new Map();
  ord.forEach((u, i) => at.set(u, i));
  const n = ord.length;
  return list
    .map((c, i) => [at.has(c.uuid) ? at.get(c.uuid) : n + i, c])
    .sort((a, b) => a[0] - b[0])
    .map((x) => x[1]);
}

/**
 * New stored order after moving uuid by dir (-1 / +1) in the shown list (uuids, as displayed). Stale entries
 * of the old order are kept after the shown ones. null = cannot move (ends, not shown).
 */
export function moveIn(ord, shown, uuid, dir) {
  const i = shown.indexOf(uuid);
  const j = i + dir;
  if (i < 0 || j < 0 || j >= shown.length) return null;
  const next = shown.slice();
  [next[i], next[j]] = [next[j], next[i]];
  const vis = new Set(next);
  return [...next, ...(ord || []).filter((u) => !vis.has(u))];
}

/** Stored map after an order change for key k (empty = key dropped: default order again). */
export function withOrder(map, k, ord) {
  const out = { ...(map || {}) };
  if (ord?.length) out[k] = ord;
  else delete out[k];
  return out;
}

/** Stored map after a collection rename (key follows) or delete (to = null: key dropped). */
export function renameKey(map, from, to) {
  if (!map || !(from in map)) return map;
  const out = { ...map };
  const v = out[from];
  delete out[from];
  if (to && !(to in out)) out[to] = v;
  return out;
}

/** "Last watched": newest first by seen time ({id: ms}); never watched after, in their order. Stable. */
export function lastSort(list, seen) {
  if (!seen || !list?.length) return list;
  return list
    .map((c, i) => [seen[c.id] || 0, i, c])
    .sort((a, b) => b[0] - a[0] || a[1] - b[1])
    .map((x) => x[2]);
}

/** Seen map after channel id played at now (oldest dropped past max). Same object when unchanged. */
export function seenPush(seen, id, now, max = SEEN_MAX) {
  if (id == null) return seen;
  const out = { ...(seen || {}), [id]: now };
  const keys = Object.keys(out);
  if (keys.length > max) {
    keys.sort((a, b) => out[a] - out[b]);
    for (const k of keys.slice(0, keys.length - max)) delete out[k];
  }
  return out;
}

/** Seen map from stored text; seeded from the Recent list (newest first) when none stored yet. */
export function seenRead(raw, recents, now = Date.now()) {
  if (raw && typeof raw === 'object' && !Array.isArray(raw)) {
    const out = {};
    for (const [k, v] of Object.entries(raw)) if (Number.isFinite(v)) out[k] = v;
    return out;
  }
  const out = {};
  (recents || []).forEach((c, i) => c?.id != null && (out[c.id] = now - (i + 1) * 1000));
  return out;
}

export const okSort = (s) => (SORTS.includes(s) ? s : 'num');

/**
 * The shown order of a group: ctx = { ord (prefs chanOrder), colls, sort, seen }. Last watched wins over a
 * custom order; no ctx / nothing stored = list as is (same array).
 */
export function arrange(list, g, ctx) {
  if (!ctx) return list;
  if (ctx.sort === 'last') return lastSort(list, ctx.seen);
  const k = orderKey(g, ctx.colls);
  return k ? applyOrder(list, ctx.ord?.[k]) : list;
}

/** Key on a grabbed row (Settings reorder: OK grabs, Up / Down move, OK / Back drops) -> -1 / 1 / 'drop' / null. */
export function grabKey(key) {
  if (key === 'ArrowUp') return -1;
  if (key === 'ArrowDown') return 1;
  if (key === 'Escape' || key === 'GoBack' || key === 'BrowserBack') return 'drop';
  return null;
}
