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
