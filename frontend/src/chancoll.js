// Named channel collections (dev59, server chancolls.py): per profile, keyed by the Dispatcharr channel uuid.
// Pure helpers, no runes: the Live guide builds one Set per collection once per list (Guide.svelte $derived),
// the row filter is a Set lookup (no request on focus, no per-render work).

export const COLL = 'c:'; // filter value of a collection in the guide's `group` state ('c:<id>')
export const collKey = (id) => COLL + id;
export const isColl = (g) => typeof g === 'string' && g.startsWith(COLL);
export const MAX_NAME = 32;

/** colls: [{ id, name, uuids }] -> Map 'c:<id>' -> Set of uuids. */
export function collSets(colls) {
  const m = new Map();
  for (const c of colls || []) m.set(collKey(c.id), new Set(c.uuids || []));
  return m;
}

/** The guide filter after the collections changed: a deleted / unknown collection falls back to All (null). */
export const groupOk = (group, sets, loaded = true) => (isColl(group) && loaded && !sets.has(group) ? null : group);

/** Pills / GroupPick entries of the collections (after Favourites, before the groups). */
export const collItems = (colls) => (colls || []).map((c) => ({ id: collKey(c.id), name: c.name, coll: true }));

/** The channel's sub menu: every collection with on = the channel is in it. */
export const memberOf = (colls, uuid) => (colls || []).map((c) => ({ id: c.id, name: c.name, on: !!uuid && (c.uuids || []).includes(uuid) }));

/** Name check like the server (trim + inner spaces folded, 1..32 chars, unique ignoring case). '' = ok. */
export function nameErr(name, colls, but = null) {
  const v = String(name ?? '')
    .split(/\s+/)
    .filter(Boolean)
    .join(' ');
  if (!v) return 'empty';
  if (v.length > MAX_NAME) return 'long';
  const k = v.toLowerCase();
  if ((colls || []).some((c) => c.id !== but && c.name.toLowerCase() === k)) return 'exists';
  return '';
}
export const cleanName = (name) =>
  String(name ?? '')
    .split(/\s+/)
    .filter(Boolean)
    .join(' ');

/** Same list with collection `id` moved by dir (-1 up, +1 down); same array when it cannot move. */
export function moved(colls, id, dir) {
  const i = colls.findIndex((c) => c.id === id);
  const j = i + dir;
  if (i < 0 || j < 0 || j >= colls.length) return colls;
  const out = colls.slice();
  [out[i], out[j]] = [out[j], out[i]];
  return out;
}

/** Same list with uuid in / out of collection id (new objects only where it changed). */
export function toggled(colls, id, uuid, on) {
  return colls.map((c) => {
    if (c.id !== id) return c;
    const has = c.uuids.includes(uuid);
    if (on === has) return c;
    return { ...c, uuids: on ? [...c.uuids, uuid] : c.uuids.filter((u) => u !== uuid) };
  });
}

/** Suggested names for a new collection (the TV keyboard is slow): i18n keys chancoll.sug.*; names = their
 * translated text, only the ones not taken yet are offered. */
export const SUGGEST = ['sports', 'news', 'kids', 'movies', 'music', 'docs'];
export const suggestions = (names, colls) => names.filter((s) => !nameErr(s, colls));
