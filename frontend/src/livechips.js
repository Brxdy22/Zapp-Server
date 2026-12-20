// Live group chips (UI idea #10): one chip per group name, near-duplicates merged ("Netflix Kids" and
// "NETFLIX KIDS", "US | Sports" and "US Sports"). Computed once per group list (Guide.svelte $derived),
// never per render or per row.

/** Merge key: case, accents, punctuation and spacing ignored. */
export const groupKey = (name) =>
  String(name || '')
    .normalize('NFKD')
    .replace(/[\u0300-\u036f]/g, '')
    .toLowerCase()
    .replace(/[^\p{L}\p{N}]+/gu, ' ')
    .trim();

const shouty = (s) => !/\p{Ll}/u.test(s); // no lowercase letter at all ("NETFLIX KIDS")

// Kept upper case in a title-cased chip: 1-2 letter words (US, UK, HD), words with a digit (4K, FHD1) and
// known channel / league initials.
const KEEP = new Set(
  'ABC AMC BBC BET CBC CBS CNN CW DAZN ESPN FHD FX HBO HGTV HLN IFC MLB MLS MSNBC MTV NBA NBC NCAA NCAAB NCAAF NCAAM NCAAW NFL NHL NHK PBS PPV RAI SEC SD SHO TBS TLC TNT TSN TV TVE UFC UHD USA VH1 VIP WNBA WWE XL'.split(' '),
);
/** "NETFLIX KIDS" -> "Netflix Kids", "US | SPORTS HD" -> "US | Sports HD"; names with a lowercase letter as they are. */
export function titleCase(s) {
  if (!s || !shouty(s)) return s;
  return s.replace(/\p{L}[\p{L}\p{N}'’]*|\p{N}[\p{L}\p{N}]*/gu, (w) => {
    if (/\p{N}/u.test(w) || w.length <= 2 || KEEP.has(w.replace(/['’]/g, ''))) return w;
    const lw = w.toLocaleLowerCase();
    return lw.charAt(0).toLocaleUpperCase() + lw.slice(1);
  });
}

/**
 * groups: [{ id, name }] in server order. Returns
 *   chips: [{ id, name, ids }] in first-seen order; id = the first group's id (so a saved / restored group
 *          id still selects its chip), name = a variant that is not all caps when one exists, else the first title-cased.
 *   of:    Map group id -> chip id (only for groups merged into another chip's id).
 */
export function mergeGroups(groups) {
  const byKey = new Map();
  const chips = [];
  const of = new Map();
  for (const g of groups || []) {
    const k = groupKey(g.name) || `#${g.id}`; // an empty / symbol-only name never merges
    let c = byKey.get(k);
    if (!c) {
      c = { id: g.id, name: g.name, ids: [g.id], ta: !!g.ta };
      byKey.set(k, c);
      chips.push(c);
      continue;
    }
    c.ids.push(g.id);
    if (g.ta) c.ta = true;
    of.set(g.id, c.id);
    if (shouty(c.name) && !shouty(g.name)) c.name = g.name;
  }
  for (const c of chips) c.name = titleCase(c.name); // only all-caps names change (once per group list)
  return { chips, of };
}

/** Chip id a channel belongs to (its group's chip). */
export const chipOf = (of, gid) => (gid == null ? null : (of.get(gid) ?? gid));

/** dev4: chips split into the Teamarr groups (beside search + Live now) and the normal chip row; server order kept in each. */
export function splitChips(chips) {
  const main = [];
  const ta = [];
  for (const c of chips || []) (c.ta ? ta : main).push(c);
  return { main, ta };
}
