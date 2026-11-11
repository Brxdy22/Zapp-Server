// Shared hover preview for the Catalog rows: one floating card for the whole page (Preview.svelte),
// opened by Shelf tiles after a short delay. Mouse (fine pointer) and keyboard focus only, never touch.
// No fetch: the card shows only what the tile already has (its art URL is the tile's, so it is cached).
const DELAY = 300;
let cur = $state.raw(null); // { c: card, r: {x, y, w, h} tile rect (viewport px), el: tile }
let tShow = 0;
let tHide = 0;
const fine = typeof matchMedia === 'function' ? matchMedia('(hover: hover) and (pointer: fine)') : null;

export const PV = {
  get cur() {
    return cur;
  },
};

export const canHover = () => !!fine?.matches;

/** Open the preview for card c over tile element el after the delay (cancels a pending close). */
export function want(c, el, delay = DELAY) {
  clearTimeout(tHide);
  clearTimeout(tShow);
  if (cur?.el === el) return;
  tShow = setTimeout(() => {
    if (!el.isConnected) return;
    const b = el.getBoundingClientRect();
    if (!b.width) return;
    cur = { c, el, r: { x: b.left, y: b.top, w: b.width, h: b.height } };
  }, delay);
}

/** Close soon (the pointer may be on its way into the card, which calls keep()). */
export function leave(ms = 140) {
  clearTimeout(tShow);
  clearTimeout(tHide);
  if (cur) tHide = setTimeout(close, ms);
}

export const keep = () => clearTimeout(tHide);

export function close() {
  clearTimeout(tShow);
  clearTimeout(tHide);
  if (cur) cur = null;
}
