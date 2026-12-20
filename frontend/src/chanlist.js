// dev109: TV "OK = channel list" overlay over the full-screen live video (ChanList.svelte, TV only).
// Pure parts (chanlist.test.js): group entries, the channels of a group, window slicing (only the rows on
// screen render, a 1 GB TV stick never builds a 1500-row DOM), moves, number jump, idle timer.
// The list reuses D.channels (already kid-filtered by the server) and the guide's parsed EPG through
// zap.now (Guide.svelte); no network per key.
import { mergeGroups, chipOf, splitChips } from './livechips.js';
import { collSets, collItems, isColl } from './chancoll.js';
import { arrange } from './chorder.js';

// digit key ('0'-'9'), else null (= tvnav-core numKey; not imported: Player.svelte is in the desktop bundle)
const numKey = (key) => (typeof key === 'string' && /^[0-9]$/.test(key) ? key : null);

export const FAV = 'fav'; // = data.svelte.js FAV (Guide group state value)
export const REC = 'rec'; // overlay only: the Recent channels (never a guide group)
export const VIS = 11; // rows on screen (TV layout is about 720 px high: header + 11 rows of 54 px)
export const IDLE_MS = 8000; // no key for this long: the list closes
export const NUM_MS = 1500; // number typed: digits gather this long

/** Open overlay hook for tvnav.js back(): close() set while the list is up. */
export const CL = { open: false, close: null };

/**
 * Group entries in the guide's TV group order, plus Recent after Favourites:
 * [{id, name, coll?}]. groups = D.groups, colls = D.colls, L = {all, favs, recent} labels.
 */
export function groupItems(groups, colls, L, chips = mergeGroups(groups).chips) {
  const { main, ta } = splitChips(chips); // dev4: Teamarr groups right after the built-ins, before the normal groups
  return [
    { id: null, name: L.all },
    { id: FAV, name: L.favs },
    { id: REC, name: L.recent },
    ...collItems(colls),
    ...ta.map((g) => ({ id: g.id, name: g.name })),
    ...main.map((g) => ({ id: g.id, name: g.name })),
  ];
}

/**
 * Context for listOf: built once per open / data change (Sets and Maps, never per key).
 * favs = D.favs ids, recents = recent channel objects (newest first).
 */
export function listCtx(channels, groups, favs, colls, recents, arr = null) {
  const merged = mergeGroups(groups);
  return { channels: channels || [], of: merged.of, chips: merged.chips, favs: new Set(favs || []), colls: collSets(colls), recents: recents || [], arr };
}

/** The channels shown for group id g (same filter as the guide's chips). Recent: newest first, only shown ones.
 * dev110: arr ({sort, ord, colls, seen}, chorder.js arrange) = the custom order / Last watched sort (not Recent). */
export function listOf(g, ctx) {
  if (g === REC || !ctx.arr) return listOf0(g, ctx);
  return arrange(listOf0(g, ctx), g, ctx.arr);
}
function listOf0(g, ctx) {
  const all = ctx.channels;
  if (g == null) return all;
  if (g === FAV) return all.filter((c) => ctx.favs.has(c.id));
  if (g === REC) {
    const by = new Map(all.map((c) => [c.id, c]));
    return ctx.recents.map((r) => by.get(r.id)).filter(Boolean);
  }
  if (isColl(g)) {
    const s = ctx.colls.get(g);
    return s ? all.filter((c) => s.has(c.uuid)) : [];
  }
  return all.filter((c) => chipOf(ctx.of, c.group_id) === g);
}

/** Position of channel id in list, -1 when not in it. */
export const indexOfCh = (list, id) => (id == null ? -1 : list.findIndex((c) => c.id === id));

/** Group to open with: the guide's group when the playing channel is in it, else All. */
export function startGroup(guideGroup, items, ctx, id) {
  if (guideGroup === undefined || guideGroup === null || !items.some((x) => x.id === guideGroup)) return null;
  return indexOfCh(listOf(guideGroup, ctx), id) >= 0 ? guideGroup : null;
}

/** Next / previous group id (wraps). */
export function stepGroup(items, g, d) {
  const n = items.length;
  if (!n) return null;
  const i = Math.max(0, items.findIndex((x) => x.id === g));
  return items[(i + d + n * 4) % n].id;
}

/** Move focus by d in a list of n: wraps on a single step press (not a key repeat), else clamps. */
export function moveBy(f, d, n, wrap = false) {
  if (n <= 0) return -1;
  const j = f + d;
  if (wrap && Math.abs(d) === 1) return (j + n) % n;
  return Math.max(0, Math.min(n - 1, j));
}

/** Top row of the window so row f is on screen (one row of margin when it can), n rows, vis on screen. */
export function viewTop(f, top, vis, n) {
  if (n <= vis) return 0;
  const max = n - vis;
  let t = top;
  if (f < t + 1) t = f - 1;
  else if (f > t + vis - 2) t = f - vis + 2;
  return Math.max(0, Math.min(max, t));
}

/** Rows that render: [{c, i}] for indexes top..top+vis-1 (never more than vis). */
export function windowRows(list, top, vis) {
  const out = [];
  for (let i = top, e = Math.min(list.length, top + vis); i < e; i++) out.push({ c: list[i], i });
  return out;
}

/** Index of the channel with this number (digits as a number, "07" = 7) in list, -1 when none. */
export function numIndex(list, digits) {
  if (!digits) return -1;
  const n = +digits;
  return list.findIndex((c) => c.number != null && c.number !== '' && +c.number === n);
}

/** Overlay keys -> action. repeat = held key. Unknown keys: null (they pass, eg media keys). */
export function keyAct(key, repeat = false) {
  const d = numKey(key);
  if (d) return { a: 'num', d };
  switch (key) {
    case 'ArrowUp':
      return { a: 'move', d: -1, wrap: !repeat };
    case 'ArrowDown':
      return { a: 'move', d: 1, wrap: !repeat };
    case 'PageUp':
    case 'ChannelUp':
      return { a: 'move', d: -(VIS - 1) };
    case 'PageDown':
    case 'ChannelDown':
      return { a: 'move', d: VIS - 1 };
    case 'Home':
      return { a: 'move', d: -1e9 };
    case 'End':
      return { a: 'move', d: 1e9 };
    case 'ArrowLeft':
      return { a: 'group', d: -1 };
    case 'ArrowRight':
      return { a: 'group', d: 1 };
    case 'Enter':
    case ' ':
      return repeat ? { a: 'none' } : { a: 'tune' }; // a held OK (from opening it) never tunes
    case 'Escape':
    case 'GoBack':
    case 'BrowserBack':
      return { a: 'close' };
    default:
      return null;
  }
}

/**
 * Full-screen live OK mapping (Player.svelte tvKey): what a short OK on the stage does.
 * multiview grid: its own (MvTv); focus on the bar: the bar's button; else full screen: the channel list;
 * docked / side tile: the control bar as before.
 */
export function okAct({ full = false, mv = false, onBar = false }) {
  if (onBar) return 'bar-button';
  if (mv) return 'mv';
  return full ? 'list' : 'bar';
}

/** Progress 0..1 of a programme {s, e} at now, null when not airing. */
export function progOf(p, now) {
  if (!p || !(p.e > p.s) || now < p.s || now >= p.e) return null;
  return (now - p.s) / (p.e - p.s);
}

/** Idle close: poke() on every key restarts it; stop() on close. */
export function idleTimer(onIdle, ms = IDLE_MS, set = setTimeout, clear = clearTimeout) {
  let tm = 0;
  return {
    poke() {
      clear(tm);
      tm = set(onIdle, ms);
    },
    stop() {
      clear(tm);
      tm = 0;
    },
  };
}
