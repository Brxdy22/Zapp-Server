// Guide info strip (UI idea #4): what the focused programme is, from the EPG already loaded. Pure helpers,
// no DOM: the strip in Guide.svelte calls these once per (debounced) focus change and on the 15 s now tick.

/** Airing state of a programme { s, e } (ms) at `now`: 'now' with progress 0..1 and minutes left,
 *  'next' with minutes until it starts, 'past', or null for a no-data placeholder. */
export function progState(p, now) {
  if (!p || p.none || !(p.e > p.s)) return null;
  if (now < p.s) return { at: 'next', inMin: Math.max(1, Math.round((p.s - now) / 60000)) };
  if (now >= p.e) return { at: 'past' };
  return { at: 'now', f: (now - p.s) / (p.e - p.s), leftMin: Math.max(1, Math.ceil((p.e - now) / 60000)) };
}

/** "1 h 5 m" / "45 m": short, no locale words needed beyond the unit letters. */
export function shortDur(min) {
  const h = Math.floor(min / 60);
  const m = min % 60;
  return h ? (m ? `${h} h ${m} m` : `${h} h`) : `${m} m`;
}

/** First line / sentence of an EPG description, capped (the strip shows one line; the cap keeps the
 *  text node small, CSS ellipsis does the rest). */
export function firstLine(desc, max = 160) {
  const s = String(desc || '').replace(/\s+/g, ' ').trim();
  if (!s) return '';
  const m = /^(.+?[.!?])(\s|$)/.exec(s);
  let out = m && m[1].length >= 24 ? m[1] : s; // a very short first "sentence" ("Live.") reads better with more
  if (out.length > max) out = out.slice(0, max - 1).replace(/\s+\S*$/, '') + '…';
  return out;
}
