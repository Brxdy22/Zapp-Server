// TV billboard D-pad step (Billboard.svelte): Left/Right on button b of nb buttons of slide i of n slides.
// -> null: not ours (a button beside it, or Left on the first slide's first button: the rail);
// -> {slide, btn}: change to that slide and focus its 'first' / 'last' button. Right past the last slide wraps.
export function bbStep(dir, b, nb, i, n) {
  const j = b + dir;
  if (j >= 0 && j < nb) return null;
  if (n < 2 || (dir < 0 && i === 0)) return null;
  return { slide: (((i + dir) % n) + n) % n, btn: dir > 0 ? 'first' : 'last' };
}
