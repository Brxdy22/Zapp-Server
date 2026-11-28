// dev97 DVR S3: pure helpers (node tested). Guide markers come as one small header beside the guide body
// (X-Zapp-Dvr: [[ch, start, end, id, recording 0/1], ...], Unix s); no header = DVR not usable here (kid profile,
// Dispatcharr down, old server): every DVR action stays hidden.
export const ASK_POLL = 15000; // ms between slot ask reads while a start is near
export const SOON = 5 * 60000; // ms: a start this close (or just past) turns the ask reads on
export const LATE = 3 * 60000; // ms after a start the reads keep going (an ask lives 60 s from T-90; defers move it)
export const LIST_EVERY = 5 * 60000; // ms: the marker list is read again at most this often while a player is open
export const OVERLAP = 60000; // ms a recording must cover a cell to mark it (no sliver at a boundary)
export const DEFAULT_FOCUS = { conflict: 'cancel', ask: 'skip' }; // safe choices: never record over / stop by default

/** Header text -> [{ch, s, e, id, rec}] (ms), or null when absent / junk (DVR not usable). */
export function parseMarks(h) {
  if (typeof h !== 'string' || !h) return null;
  let a;
  try {
    a = JSON.parse(h);
  } catch {
    return null;
  }
  if (!Array.isArray(a)) return null;
  const out = [];
  for (const m of a)
    if (Array.isArray(m) && m.length >= 4 && m.slice(0, 4).every((x) => Number.isInteger(x) && x > 0) && m[2] > m[1])
      out.push({ ch: m[0], s: m[1] * 1000, e: m[2] * 1000, id: m[3], rec: m[4] === 1 });
  return out;
}

/** /api/dvr/recordings items -> the same marks (scheduled / recording rows only). */
export function marksOfItems(items) {
  const out = [];
  for (const r of Array.isArray(items) ? items : [])
    if (r && (r.status === 'scheduled' || r.status === 'recording') && r.ch && r.start && r.end > r.start)
      out.push({ ch: r.ch, s: r.start * 1000, e: r.end * 1000, id: r.id, rec: r.status === 'recording', title: r.title || '' });
  return out;
}

/** marks -> Map ch -> marks sorted by start (one build per change; a cell lookup reads one short list). */
export function indexMarks(list) {
  const idx = new Map();
  for (const m of list || []) {
    let a = idx.get(m.ch);
    if (!a) idx.set(m.ch, (a = []));
    a.push(m);
  }
  for (const a of idx.values()) a.sort((x, y) => x.s - y.s);
  return idx;
}

/** The mark covering cell [s, e) of channel ch by at least OVERLAP (or the whole cell when shorter), or null. */
export function markFor(idx, ch, s, e) {
  const a = idx?.get(ch);
  if (!a) return null;
  const need = Math.min(OVERLAP, Math.max(1, e - s));
  for (const m of a) {
    if (m.s >= e) break;
    if (Math.min(m.e, e) - Math.max(m.s, s) >= need) return m;
  }
  return null;
}

/** The mark on channel ch at time t (live player: red dot, Extend / Stop), or null. */
export function markAt(idx, ch, t) {
  for (const m of idx?.get(ch) || []) if (m.s <= t && t < m.e) return m;
  return null;
}

/** Should the slot asks be read now? A scheduled start within SOON ahead or LATE past. */
export function asksDue(list, now) {
  for (const m of list || []) if (!m.rec && m.s - now <= SOON && now - m.s <= LATE) return true;
  return false;
}

/** ms until asksDue turns true (Infinity: nothing scheduled; 0: due now). No timer when Infinity. */
export function asksWait(list, now) {
  let w = Infinity;
  for (const m of list || []) {
    if (m.rec) continue;
    if (now - m.s > LATE) continue;
    w = Math.min(w, Math.max(0, m.s - SOON - now));
  }
  return w;
}

/** The asks this player must show: one whose victims include a channel a tile plays. */
export function asksFor(asks, playing) {
  const on = new Set(playing.filter(Boolean));
  return (Array.isArray(asks) ? asks : []).filter((a) => a && Number.isInteger(a.rec) && (a.victims || []).some((c) => on.has(c)));
}

/** Seconds left on an ask (from its server expiry, Unix s), never below 0. */
export const secsLeft = (expires, now) => Math.max(0, Math.ceil(expires - now / 1000));

/** Dialog state machine. kind 'conflict' | 'ask'. Events: 'tick' (now), 'answer' (choice), 'close'.
 *  An ask that runs out closes as 'timeout' (the server skips on its own): it NEVER turns into allow. */
export function dlgInit(kind, data, now) {
  return { kind, data, focus: DEFAULT_FOCUS[kind], left: kind === 'ask' ? secsLeft(data.expires, now) : null, done: null };
}
export function dlgStep(st, ev, arg) {
  if (!st || st.done) return st;
  if (ev === 'tick') {
    if (st.kind !== 'ask') return st;
    const left = secsLeft(st.data.expires, arg);
    return left > 0 ? { ...st, left } : { ...st, left: 0, done: 'timeout' };
  }
  if (ev === 'answer') {
    const ok = st.kind === 'ask' ? ['allow', 'skip'] : ['record', 'cancel'];
    return ok.includes(arg) ? { ...st, done: arg } : st;
  }
  if (ev === 'close') return { ...st, done: st.kind === 'ask' ? 'skip' : 'cancel' }; // Esc / Back = the safe one
  return st;
}

/** 409 conflict -> what the dialog says: {kind: 'recs' (n recordings already there) | 'full' (n slots in use), n}. */
export function conflictText(cf) {
  const n = Array.isArray(cf?.overlaps) ? cf.overlaps.length : 0;
  if (n) return { kind: 'recs', n };
  return { kind: 'full', n: Number.isInteger(cf?.used) ? cf.used : 0 };
}
