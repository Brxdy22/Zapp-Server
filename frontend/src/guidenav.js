// dev144: TV Live guide D-pad picks (Guide.svelte onKey), pure. Rows [{progs: [{s, e}]}] (ms), sel {r, p} (p -1 =
// channel column). Up / Down keep the time column (no drift to the left on long shows), a held Up / Down (or
// PageUp / PageDown) steps a page, no wrap at the ends.

export const PAGE = 8; // rows per page step
export const PAGE_MS = 160; // a held Up / Down: at most one page step per this (a fast TV repeat stays readable)

/** Index of the programme airing at t, else the last one starting before t, else 0 (-1: no programmes). */
export function progAt(progs, t) {
  if (!progs?.length) return -1;
  let j = 0;
  for (let i = 0; i < progs.length; i++) {
    const p = progs[i];
    if (p.s <= t && t < p.e) return i;
    if (p.s <= t) j = i;
  }
  return j;
}

/** The time column a cell stands for: its start, not left of the view's left edge (viewT) and, while it airs,
 * not before now. Always inside the programme. null for no programme. */
export function colTime(p, viewT, now) {
  if (!p) return null;
  let t = Math.max(p.s, viewT ?? p.s);
  if (p.s <= now && now < p.e) t = Math.max(t, now);
  return Math.min(t, p.e - 1);
}

/** Up / Down by d rows (±1 or ±PAGE) from sel, clamped (no wrap). t = the time column (channel column stays
 * there). -> {r, p} */
export function vStep(rows, sel, d, t) {
  const n = rows?.length || 0;
  if (!n) return sel;
  const r = Math.min(n - 1, Math.max(0, sel.r + d));
  if (sel.p < 0 || t == null) return { r, p: -1 };
  return { r, p: Math.max(0, progAt(rows[r].progs, t)) };
}

/**
 * What an Up / Down / PageUp / PageDown key does in the grid. held = the key is held (e.repeat, or a 2nd keydown
 * of it before the keyup, Sony WebView). -> { d } a row step, 'leave' (Up on the first row, short press: tvnav.js
 * moves to the header: day pills), 'top' (held Up already on the first row: first channel, Now, list top),
 * null (not a vertical key).
 */
export function vKey(key, r, held) {
  const up = key === 'ArrowUp' || key === 'PageUp';
  if (!up && key !== 'ArrowDown' && key !== 'PageDown') return null;
  const page = held || key === 'PageUp' || key === 'PageDown';
  if (up && r === 0) return key === 'ArrowUp' && !held ? 'leave' : 'top';
  return { d: (up ? -1 : 1) * (page ? PAGE : 1) };
}

/** A held key's page step is due (at most one per PAGE_MS). */
export const pageDue = (last, now) => !(now - last < PAGE_MS);
