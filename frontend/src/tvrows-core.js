// dev141 Settings > TV home rows (pure, node-tested): the profile pref tvRows = [{ k }] in launcher order,
// k = 'g:<group id>' | 'c:<collection id>' | 'live'; at most ROWS_MAX group / collection rows plus Live now.
// Never set = [{ k: 'live' }] (tvrows.py DEF_ROWS): Live now on, group rows opt-in.
export const ROWS_MAX = 3;
export const LIVE = 'live';
const KEY = /^(g:\d{1,9}|c:\d{1,9}|live)$/;

/** The pref as a clean list (bad entries and dupes dropped, cap kept). */
export function rowsOf(v) {
  if (v == null) return [{ k: LIVE }];
  if (!Array.isArray(v)) return [];
  const out = [];
  let n = 0;
  for (const r of v) {
    const k = r?.k;
    if (typeof k !== 'string' || !KEY.test(k) || out.some((x) => x.k === k)) continue;
    if (k !== LIVE && ++n > ROWS_MAX) continue;
    out.push({ k });
  }
  return out;
}

export const liveOn = (rows) => rows.some((r) => r.k === LIVE);
export const extras = (rows) => rows.filter((r) => r.k !== LIVE).length;

/** Live now on (first row) / off. */
export function setLive(rows, on) {
  const rest = rows.filter((r) => r.k !== LIVE);
  return on ? [{ k: LIVE }, ...rest] : rest;
}

/** Add a group / collection row at the end (same list when full or already there). */
export function addRow(rows, k) {
  if (!KEY.test(k || '') || k === LIVE || rows.some((r) => r.k === k) || extras(rows) >= ROWS_MAX) return rows;
  return [...rows, { k }];
}

export const removeRow = (rows, k) => rows.filter((r) => r.k !== k);

/** Move row k one place up (dir -1) or down (1); same list at an end. */
export function moveRow(rows, k, dir) {
  const i = rows.findIndex((r) => r.k === k);
  const j = i + dir;
  if (i < 0 || j < 0 || j >= rows.length) return rows;
  const out = rows.slice();
  [out[i], out[j]] = [out[j], out[i]];
  return out;
}

export const groupKey = (id) => `g:${id}`;
export const collKey = (id) => `c:${id}`;

/** Display name of a row key from the profile's groups / collections; null = not in the profile's list. */
export function rowName(k, groups, colls, liveName) {
  if (k === LIVE) return liveName;
  const [kind, id] = [k.slice(0, 1), Number(k.slice(2))];
  const hit = (kind === 'g' ? groups : colls)?.find((x) => x.id === id);
  return hit ? hit.name : null;
}

/** Picker options: groups then collections the profile can see, minus rows already chosen. */
export function choices(rows, groups, colls) {
  const used = new Set(rows.map((r) => r.k));
  return [
    ...(groups || []).map((g) => ({ k: groupKey(g.id), name: g.name, coll: false })),
    ...(colls || []).map((c) => ({ k: collKey(c.id), name: c.name, coll: true })),
  ].filter((o) => !used.has(o.k));
}
