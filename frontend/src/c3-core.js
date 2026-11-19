// Pure helpers for recent channels, EPG reminders and accent colours (no DOM, no runes: node --test).

/** Accent presets ('' = the built-in blue). Same list in backend/zapp/settings.py. */
export const ACCENTS = ['', 'teal', 'green', 'amber', 'orange', 'red', 'pink', 'violet'];
/** Swatch colour per preset (dark theme value), for the picker only; the real values live in accent.css. */
export const SWATCH = {
  '': '#4cc3ff',
  teal: '#2dd4bf',
  green: '#4ade80',
  amber: '#fbbf24',
  orange: '#fb923c',
  red: '#f87171',
  pink: '#f472b6',
  violet: '#a78bfa',
};

// ---------- recent channels ----------
export const RECENT_MAX = 12;
const small = (c) => ({ id: c.id, name: c.name, number: c.number ?? null, logo_id: c.logo_id ?? null });

/** New list with `ch` first (deduped by id, capped). Returns the same list when ch is already first. */
export function pushRecent(list, ch, max = RECENT_MAX) {
  if (!ch || ch.id == null) return list;
  if (list[0]?.id === ch.id) return list;
  return [small(ch), ...list.filter((c) => c.id !== ch.id)].slice(0, max);
}

/** Stored value -> clean list (bad entries dropped). */
export function readRecent(raw) {
  if (!Array.isArray(raw)) return [];
  return raw.filter((c) => c && (typeof c.id === 'number' || typeof c.id === 'string') && typeof c.name === 'string').slice(0, RECENT_MAX);
}

/** Channel Backspace goes to: the newest recent one that is not playing now. */
export const lastOf = (list, curId) => list.find((c) => c.id !== curId) || null;

// ---------- reminders ----------
export const REM_MAX = 100;
export const LEAD = 60 * 1000; // notify this long before the start
export const remKey = (chId, s) => `${chId}:${s}`;

/** Reminder record for a guide programme ({ title, s, e } in ms) on channel ch. */
export function makeRem(ch, prog) {
  return {
    k: remKey(ch.id, prog.s),
    ch: ch.id,
    name: ch.name,
    logo_id: ch.logo_id ?? null,
    title: String(prog.title || ''),
    s: prog.s,
    e: prog.e,
  };
}

/** Stored value -> clean list sorted by start; programmes already over are dropped. */
export function readRems(raw, now) {
  if (!Array.isArray(raw)) return [];
  const ok = raw.filter((r) => r && typeof r.k === 'string' && Number.isFinite(r.s) && Number.isFinite(r.e) && r.e > now);
  return ok.sort((a, b) => a.s - b.s).slice(0, REM_MAX);
}

/** Add or remove (toggle) the reminder for prog on ch. */
export function toggleRem(list, ch, prog) {
  const k = remKey(ch.id, prog.s);
  if (list.some((r) => r.k === k)) return list.filter((r) => r.k !== k);
  return [...list, makeRem(ch, prog)].sort((a, b) => a.s - b.s).slice(0, REM_MAX);
}

// Server rows (GET /api/reminders, dev65: shared by the default profile's devices + AerioTV via Dispatcharr):
// [channel id, start s, end s, title, channel name].
/** Server row -> reminder record (logo from the local record of the same key, when there is one). */
export function fromRow(r, logos) {
  const s = r[1] * 1000;
  const k = remKey(r[0], s);
  return { k, ch: r[0], name: r[4] || '', logo_id: logos?.get(k) ?? null, title: r[3] || '', s, e: r[2] * 1000 };
}
/** Reminder record -> server row. */
export const toRow = (x) => [x.ch, Math.floor(x.s / 1000), Math.ceil(x.e / 1000), x.title || '', x.name || ''];
/** Server rows -> clean local list (same rules as readRems), local logos kept. */
export function fromRows(rows, local, now) {
  const logos = new Map((local || []).map((x) => [x.k, x.logo_id]));
  return readRems((Array.isArray(rows) ? rows : []).filter((r) => Array.isArray(r) && r.length >= 3).map((r) => fromRow(r, logos)), now);
}

/** Can a reminder be set for this programme? (real programme, not started yet) */
export const remOk = (prog, now) => !!prog && !prog.none && Number.isFinite(prog.s) && prog.s > now;

/**
 * Split at `now`: due = fire now (start - LEAD reached, programme not over), keep = still waiting,
 * next = ms timestamp of the next due moment (or null).
 */
export function splitDue(list, now, lead = LEAD) {
  const due = [];
  const keep = [];
  let next = null;
  for (const r of list) {
    if (r.e <= now) continue; // over: drop quietly (tab was closed)
    if (r.s - lead <= now) due.push(r);
    else {
      keep.push(r);
      if (next == null || r.s - lead < next) next = r.s - lead;
    }
  }
  return { due, keep, next };
}
