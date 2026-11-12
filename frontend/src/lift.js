// Apple TV style tile lift, shared by every title tile (Shelf rows / grids, Movies & Series grid, recent
// channels). The lift itself is CSS (lift.css: .lift:hover / :focus-visible .lift-art). This action, put
// on the tiles' container, only (1) picks the scale origin so a tile at the container's left / right edge
// grows inward (never cut by a scroll clip) and (2) adds a small pointer tilt (mouse, fine pointer, motion
// allowed): delegated listeners, one rect read per tile entered (dropped on any scroll), at most one CSS
// var write per animation frame. No per-tile handlers, no state, no layout work.
import './lift.css';

const mq = (q) => (typeof matchMedia === 'function' ? matchMedia(q) : null);
const fine = mq('(hover: hover) and (pointer: fine)');
const calm = mq('(prefers-reduced-motion: reduce)');
const TILT = 4; // max degrees
const EDGE = 12; // px from the container edge that counts as "at the edge"

export function lift(node) {
  let lit = null; // .lift-art of the tile under the pointer
  let box = null; // its rect (cached; dropped on scroll)
  let px = 0,
    py = 0,
    raf = 0;

  function artAt(e) {
    const t = e.target.closest?.('.lift');
    return t && node.contains(t) ? t.querySelector('.lift-art') : null;
  }
  function aim(a) {
    const r = a.getBoundingClientRect();
    const s = node.getBoundingClientRect();
    const o = r.left - s.left < EDGE ? 'left center' : s.right - r.right < EDGE ? 'right center' : '';
    if (a.style.transformOrigin !== o) a.style.transformOrigin = o;
    return r;
  }
  function untilt() {
    if (lit) {
      lit.style.removeProperty('--rx');
      lit.style.removeProperty('--ry');
    }
    lit = box = null;
  }
  function tilt() {
    raf = 0;
    const a = lit;
    if (!a) return;
    const r = box || (box = a.getBoundingClientRect());
    if (!r.width || !r.height) return;
    const x = Math.max(0, Math.min(1, (px - r.left) / r.width));
    const y = Math.max(0, Math.min(1, (py - r.top) / r.height));
    a.style.setProperty('--ry', `${((x - 0.5) * 2 * TILT).toFixed(2)}deg`);
    a.style.setProperty('--rx', `${((0.5 - y) * 2 * TILT).toFixed(2)}deg`);
  }
  function over(e) {
    const a = artAt(e);
    if (a === lit) return;
    untilt();
    if (!a) return;
    const r = aim(a);
    if (e.pointerType === 'mouse' && fine?.matches && !calm?.matches) {
      lit = a;
      box = r;
    }
  }
  function move(e) {
    if (!lit) return;
    px = e.clientX;
    py = e.clientY;
    raf || (raf = requestAnimationFrame(tilt));
  }
  function out() {
    cancelAnimationFrame(raf);
    raf = 0;
    untilt();
  }
  function focusIn(e) {
    const a = artAt(e);
    if (a) aim(a);
  }
  const drop = () => (box = null); // the lifted tile moved: re-read its rect on the next frame

  const pas = { passive: true };
  node.addEventListener('pointerover', over, pas);
  node.addEventListener('pointermove', move, pas);
  node.addEventListener('pointerleave', out, pas);
  node.addEventListener('focusin', focusIn);
  addEventListener('scroll', drop, { capture: true, passive: true });
  return {
    destroy() {
      cancelAnimationFrame(raf);
      node.removeEventListener('pointerover', over, pas);
      node.removeEventListener('pointermove', move, pas);
      node.removeEventListener('pointerleave', out, pas);
      node.removeEventListener('focusin', focusIn);
      removeEventListener('scroll', drop, { capture: true });
    },
  };
}
