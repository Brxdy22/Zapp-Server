// TV multiview: pure helpers (no runes, node --test). Only the lazy TV chunk imports this (MvTv.svelte).
// Rects are fractions of a 16:9 box: { x, y, w, h } (0..1). Tiles are positional (index 0-3 = one <video>
// each, never moved in the DOM); order = the tile indices in screen order, spot = hero tile (-1 none).

const R = (x, y, w, h) => ({ x, y, w, h });
export const FULL = R(0, 0, 1, 1);

/** Layout by tile count (AerioTV grid math, max 4): 1 full, 2 side by side, 3 big left + 2 stacked right,
 *  4 = 2x2. hero (spotlight): 2 = big + 1, 4 = big + 3 stacked; 3 is already big + 2. Every rect is 16:9. */
export function rectsFor(n, hero = false) {
  if (n <= 1) return [FULL];
  if (n === 2)
    return hero ? [R(0, 1 / 6, 2 / 3, 2 / 3), R(2 / 3, 1 / 3, 1 / 3, 1 / 3)] : [R(0, 0.25, 0.5, 0.5), R(0.5, 0.25, 0.5, 0.5)];
  if (n === 3) return [R(0, 1 / 6, 2 / 3, 2 / 3), R(2 / 3, 1 / 6, 1 / 3, 1 / 3), R(2 / 3, 0.5, 1 / 3, 1 / 3)];
  if (hero) return [R(0, 0.125, 0.75, 0.75), R(0.75, 0.125, 0.25, 0.25), R(0.75, 0.375, 0.25, 0.25), R(0.75, 0.625, 0.25, 0.25)];
  return [R(0, 0, 0.5, 0.5), R(0.5, 0, 0.5, 0.5), R(0, 0.5, 0.5, 0.5), R(0.5, 0.5, 0.5, 0.5)];
}

/** Screen order of the tiles that have a channel (spotlight tile first). */
export function ranks(order, filled, spot = -1) {
  const r = order.filter((i) => filled[i]);
  return spot >= 0 && filled[spot] && r.length > 1 ? [spot, ...r.filter((i) => i !== spot)] : r;
}

/** Rect per tile index (null = empty tile). solo = one tile full screen: it gets FULL, the others keep their
 *  grid rect with off: true (drawn hidden, kept mounted). */
export function placeTiles(order, filled, spot = -1, solo = -1) {
  const out = filled.map(() => null);
  const rk = ranks(order, filled, spot);
  const rs = rectsFor(rk.length, rk.length > 1 && spot >= 0 && rk[0] === spot);
  rk.forEach((t, k) => (out[t] = rs[k]));
  if (solo >= 0 && out[solo]) out.forEach((r, t) => r && (out[t] = t === solo ? FULL : { ...r, off: true }));
  return out;
}

const E = 1e-6;
const span = (a0, al, b0, bl) => Math.max(0, Math.min(a0 + al, b0 + bl) - Math.max(a0, b0));

/** Nearest tile from tile i in dir ('left' | 'right' | 'up' | 'down') by the rects on screen: tiles past the
 *  edge, those overlapping on the cross axis first, then the smallest gap, the largest overlap, the closest
 *  centre. -1 = nothing that way (edge). Works for any layout and holes. */
export function neighbor(rects, i, dir) {
  const a = rects[i];
  if (!a) return -1;
  const h = dir === 'left' || dir === 'right';
  let best = -1,
    bk = null;
  rects.forEach((b, j) => {
    if (!b || b.off || j === i) return;
    let gap;
    if (dir === 'right') gap = b.x - (a.x + a.w);
    else if (dir === 'left') gap = a.x - (b.x + b.w);
    else if (dir === 'down') gap = b.y - (a.y + a.h);
    else if (dir === 'up') gap = a.y - (b.y + b.h);
    else return;
    if (gap < -E) return;
    const ov = h ? span(a.y, a.h, b.y, b.h) : span(a.x, a.w, b.x, b.w);
    const cd = h ? Math.abs(a.y + a.h / 2 - (b.y + b.h / 2)) : Math.abs(a.x + a.w / 2 - (b.x + b.w / 2));
    const k = [ov > E ? 0 : 1, Math.max(0, gap), -ov, cd];
    if (!bk || cmp(k, bk) < 0) (best = j), (bk = k);
  });
  return best;
}
function cmp(a, b) {
  for (let i = 0; i < a.length; i++) if (Math.abs(a[i] - b[i]) > E) return a[i] - b[i];
  return 0;
}

/** Move mode: tile a trades places with tile b. The spotlight stays on the hero spot (follows the swap). */
export function swapTiles(order, spot, a, b) {
  const o = order.slice();
  const ia = o.indexOf(a),
    ib = o.indexOf(b);
  if (ia < 0 || ib < 0 || a === b) return { order: o, spot };
  [o[ia], o[ib]] = [o[ib], o[ia]];
  return { order: o, spot: spot === a ? b : spot === b ? a : spot };
}

/** Newest tile last: order after a channel went into tile t. */
export const toEnd = (order, t) => [...order.filter((i) => i !== t), t];

/** First empty tile under the cap, -1 = full. */
export function freeTile(filled, cap) {
  for (let i = 0; i < Math.min(cap, filled.length); i++) if (!filled[i]) return i;
  return -1;
}

/** Audio after the audio tile is removed: the newest tile left (last in order), -1 = none. */
export function audioAfter(order, filled, gone) {
  for (let k = order.length - 1; k >= 0; k--) if (order[k] !== gone && filled[order[k]]) return order[k];
  return -1;
}

/** Back key in the full-screen grid, one step at a time: the Leave dialog closes, move mode ends, one tile
 *  full screen goes back to the grid, else the "Leave multiview?" dialog opens. */
export function backStep({ dlg = false, move = false, solo = false } = {}) {
  if (dlg) return 'dlg';
  if (move) return 'move';
  if (solo) return 'solo';
  return 'leave';
}

/** A saved tile order: a permutation of 0..n-1, else the default. */
export function validOrder(o, n = 4) {
  const d = Array.from({ length: n }, (_, i) => i);
  if (!Array.isArray(o) || o.length !== n) return d;
  return [...o].sort((a, b) => a - b).every((v, i) => v === i) ? o.slice() : d;
}

/** Pick mode keys (MvPick banner, between the guide filters and the grid). change: change-channel mode;
 *  n: staged channels; where: 'grid' (top row) | 'filters' | 'banner' | other. Returns 'play' (media Play /
 *  Pause with 2+ staged), 'banner' (focus its Play, or Cancel in change mode), 'grid' or null (normal nav). */
export const MEDIA_PLAY = new Set(['MediaPlayPause', 'MediaPlay']);
export const pickReady = (change, n) => !change && n >= 2;
export function pickKey(key, { change = false, n = 0, where = '' } = {}) {
  if (MEDIA_PLAY.has(key)) return pickReady(change, n) ? 'play' : null;
  if (key === 'ArrowUp' && where === 'grid') return 'banner';
  if (key === 'ArrowDown' && where === 'filters') return 'banner';
  if (key === 'ArrowDown' && where === 'banner') return 'grid';
  return null;
}
