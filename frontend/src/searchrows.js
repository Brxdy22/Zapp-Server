// Search box (CatSearch.svelte) pure helpers: flat keyboard row list and the 'why it matched' chip.
// No Svelte, unit-tested in searchrows.test.js.

const enc = (s) => encodeURIComponent(s);
export const GROUPS = ['movies', 'series'];

// Render order: channels, movies (+ see all), series (+ see all), people. key unique per row.
export function buildRows(res) {
  if (!res) return [];
  const out = [];
  for (const c of res.channels?.items || []) out.push({ t: 'ch', key: `c${c.id}`, href: `#/live/${c.id}`, c });
  for (const g of GROUPS) {
    const grp = res[g];
    if (!grp) continue;
    const kind = g === 'movies' ? 'movie' : 'series';
    for (const c of grp.items) out.push({ t: g, key: `${g}${c.id}`, href: `#/vod/${kind}/${c.id}`, c });
    if (grp.total > grp.items.length)
      out.push({ t: g, all: true, key: `${g}-all`, href: `#/${g}?q=${enc(res.q)}`, n: grp.total });
  }
  for (const c of res.people?.items || []) out.push({ t: 'people', key: `p${c.id}`, href: `#/vod/person/${c.id}`, c });
  return out;
}

export const totalOf = (res) =>
  res ? ['channels', ...GROUPS, 'people'].reduce((n, g) => n + (res[g]?.total || 0), 0) : 0;

const WHY = new Set(['kw', 'cast', 'dir', 'creator', 'coll', 'alt', 'genre', 'plot']);
// chip: [i18n key, vars] or null (unknown kind from a newer server: no chip)
export function whyChip(w) {
  if (!w || !WHY.has(w.t)) return null;
  return [`search.why.${w.t}`, { v: w.v || '' }];
}
