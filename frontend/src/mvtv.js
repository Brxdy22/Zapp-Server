// TV multiview actions (lazy TV chunk: Guide hold menu, MvTv.svelte, TvBar.svelte). Tiles stay positional:
// a channel goes into the first free tile and that tile moves to the end of the screen order (newest last).
import { P, T, MV, playIn, zapTile } from './player.svelte.js';
import { freeTile, toEnd } from './mvnav.js';

export const filled = () => T.map((t) => !!t.ch);
export const count = () => T.reduce((n, t) => n + (t.ch ? 1 : 0), 0);
export const cap = () => Math.min(4, P.layout);
export const inMv = (id) => T.some((t) => t.ch?.id === id);

/** Channel into the next free tile. Nothing playing: it becomes the sound tile. -> tile index, -1 = full,
 *  -2 = already in multiview. */
export function addTile(ch) {
  if (P.off || !P.ch) {
    zapTile(P.active, ch);
    return P.active;
  }
  if (inMv(ch.id)) return -2;
  const j = freeTile(filled(), cap());
  if (j < 0) return -1;
  MV.order = toEnd(MV.order, j);
  playIn(j, ch);
  return j;
}

// Several channels in: 300 ms apart, so the tiles do not all start (playlist, decoder) in the same frame
export function addMany(chs, gap = 300) {
  chs.forEach((ch, k) => (k ? setTimeout(() => addTile(ch), k * gap) : addTile(ch)));
}

// Pick mode: the Live guide picks channels for multiview (MvPick.svelte banner). tile -1 = add (staged, then
// Play / Done), i = change the channel of tile i. From full screen (tile menu, control bar) the grid closes
// and the guide grid gets the focus; on another page the Live tab opens first.
export function startPick(tile = -1, id = null) {
  MV.pick = { tile, id };
  if (P.full) {
    document.activeElement?.blur?.(); // the bar button had it: focus goes to the guide, not back to the bar
    P.full = false;
  }
  const grid = () => document.querySelector('.guide .grid');
  if (!grid()) location.hash = P.ch && !P.off ? `#/live/${P.ch.id}` : '#/live';
  let n = 0;
  const go = () => {
    const g = grid();
    if (g) return g.focus({ preventScroll: true });
    if (++n < 40) setTimeout(go, 50);
  };
  setTimeout(go, 30);
}
