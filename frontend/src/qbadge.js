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

// dev93: info badges next to the quality chips, i18n keys (badge.*): "subs" = the server's probe saw a text subtitle
// track (card sb: 1; only titles played before have a probe), "new" = added within 14 days and not part of the
// first import (card nw: 1, playback.is_new: index data, nothing fetched per card). Cheap: two field reads.
/** Info badge keys of a card, in order. tag: the shelf already says "Just added" (no second "New"). */
export function infoChips(c) {
  if (!c) return [];
  const out = [];
  if (c.nw && c.tag !== 'Just added') out.push('new');
  if (c.sb) out.push('subs');
  return out;
}

/** Title page chips: details qa (probe), else the name flag of the details or the seed card. */
export function pageChips(d, s) {
  if (Array.isArray(d?.qa) && d.qa.length) return d.qa.slice(0, 4); // dev93: + SUB
  const q = d?.q ?? s?.q;
  return q ? [q] : [];
}

export const chipTitle = (x) => LONG[x] || x;
