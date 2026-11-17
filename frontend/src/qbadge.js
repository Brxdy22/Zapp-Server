// Quality chips (0.6-dev49). Server: titles.py name flag `q` ("4K"), quality.py probe flags
// (tiles: `qs`, max 2: 4K + DV/HDR; title page: `qa`: 4K, DV/HDR10/HLG, 5.1/7.1). Positive only:
// no chip = unknown. Old servers send only `q`. CSS-only chips (.qb), no images.
export const TILE_MAX = 2;

const LONG = { DV: 'Dolby Vision', HDR: 'HDR', HDR10: 'HDR10', HLG: 'HLG', '5.1': '5.1 surround', '7.1': '7.1 surround', '4K': '4K' };

/** Tile chips of a card: probe chips (qs) else the name flag, capped at TILE_MAX. */
export function tileChips(c, max = TILE_MAX) {
  if (!c) return [];
  const qs = Array.isArray(c.qs) && c.qs.length ? c.qs : c.q ? [c.q] : [];
  return qs.slice(0, max);
}

/** Title page chips: details qa (probe), else the name flag of the details or the seed card. */
export function pageChips(d, s) {
  if (Array.isArray(d?.qa) && d.qa.length) return d.qa.slice(0, 3);
  const q = d?.q ?? s?.q;
  return q ? [q] : [];
}

export const chipTitle = (x) => LONG[x] || x;
