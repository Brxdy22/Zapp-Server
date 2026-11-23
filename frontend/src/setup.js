// dev73 first-run helpers (pure, no Svelte): the Server tab setup check card (from /api/stats "setup",
// already polled there: no extra request), the empty Catalog state and the onboarding tips strip storage.

/** /api/stats setup -> rows for the card. st: ok | bad | wait (not known yet) | opt (optional, off). */
export function setupRows(su) {
  if (!su) return null;
  const dc = !su.configured ? 'unset' : su.reach ? 'ok' : 'down';
  const auth = !su.reach ? 'wait' : su.auth === true ? 'ok' : su.auth === false ? 'bad' : 'wait';
  const ch = su.channels == null ? 'wait' : su.channels > 0 ? 'ok' : 'bad';
  const rows = [
    { id: 'dc', st: dc === 'ok' ? 'ok' : 'bad', hint: dc === 'ok' ? null : dc === 'unset' ? 'dcUnset' : 'dcDown' },
    { id: 'auth', st: auth, hint: auth === 'bad' ? 'authBad' : null },
    { id: 'tmdb', st: su.tmdb ? 'ok' : 'opt', hint: su.tmdb ? null : 'tmdbOff' },
    { id: 'channels', st: ch, hint: ch === 'bad' ? 'chNone' : ch === 'wait' && su.reach ? 'chWait' : null, n: su.channels },
  ];
  return { rows, ok: rows.every((r) => r.st === 'ok' || r.st === 'opt') };
}

/** Catalog tab payload (/api/playback) -> null (normal), 'building' or 'empty'. Only once the server has
 *  built its first answer (ready), so a full library never flashes the empty card on start. */
export function emptyState(d) {
  if (!d || !d.ready) return null;
  const c = d.catalog || {};
  if (c.channels > 0 || c.movies?.count > 0 || c.series?.count > 0) return null;
  const ix = d.index || {};
  return ix.movies?.building || ix.series?.building ? 'building' : 'empty';
}

// Onboarding tips: dismissed ids per profile in localStorage (sfx from profiles.svelte.js). "all" = strip off.
export const TIPS = ['live', 'mine', 'settings'];
export const tipsKey = (sfx = '') => 'zapp.tips' + sfx;

/** stored value -> ids still to show ([] = nothing to show) */
export function tipsLeft(raw) {
  if (raw === 'all') return [];
  let gone = [];
  try {
    const v = raw ? JSON.parse(raw) : [];
    if (Array.isArray(v)) gone = v;
  } catch {}
  return TIPS.filter((id) => !gone.includes(id));
}

/** ids left after dismissing one -> value to store ('all' once none is left) */
export const tipsStore = (left) => (left.length ? JSON.stringify(TIPS.filter((id) => !left.includes(id))) : 'all');
