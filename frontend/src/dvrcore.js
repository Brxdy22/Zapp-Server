// dev97 DVR S3: pure helpers (node tested). Guide markers come as one small header beside the guide body
// (X-Zapp-Dvr: [[ch, start, end, id, recording 0/1], ...], Unix s); no header = DVR not usable here (kid profile,
// Dispatcharr down, old server): every DVR action stays hidden.
export const ASK_POLL = 15000; // ms between slot ask reads while a start is near
export const SOON = 5 * 60000; // ms: a start this close (or just past) turns the ask reads on
export const LATE = 3 * 60000; // ms after a start the reads keep going (an ask lives 60 s from T-90; defers move it)
export const OVERLAP = 60000; // ms a recording must cover a cell to mark it (no sliver at a boundary)
export const DEFAULT_FOCUS = { conflict: 'cancel', ask: 'skip', series: 'cancel', disk: 'cancel' }; // safe choices: never record over / stop by default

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
  for (const r of Array.isArray(items) ? items : []) {
    const m = markOfItem(r);
    if (m) out.push(m);
  }
  return out;
}

/** One /api/dvr/recordings item (or a POST /api/dvr/record answer's item) -> its mark, or null when not active. */
export function markOfItem(r) {
  if (!r || (r.status !== 'scheduled' && r.status !== 'recording') || !r.ch || !r.start || !(r.end > r.start)) return null;
  return { ch: Number(r.ch), s: r.start * 1000, e: r.end * 1000, id: r.id, rec: r.status === 'recording', title: r.title || '' };
}

// dev98 optimistic marks: a write's effect shows at once (the cell / dot / button changes on the click's answer)
// and survives a list read that does not show it yet (Dispatcharr writes a fresh row's status a moment later; a
// guide header can be older than the write). Each entry lives PEND_MS, then the server list alone counts.
export const PEND_MS = 20000;

/** marks + pending {add: Map id -> mark, gone: Map id -> {until}} -> the marks to show (pure; tiny lists). */
export function applyPend(list, pend, now) {
  const out = [];
  const seen = new Set();
  for (const m of list || []) {
    const g = pend?.gone?.get(m.id);
    if (g && g.until > now) continue; // stopped / cancelled here: hidden even if the list is a moment old
    const a = pend?.add?.get(m.id);
    out.push(a && a.until > now && a.e !== m.e ? { ...m, e: a.e } : m); // an extend the list does not have yet
    seen.add(m.id);
  }
  for (const a of pend?.add?.values() || []) if (a.until > now && !seen.has(a.id) && !pend?.gone?.has(a.id)) out.push(a);
  return out;
}

/** Drop expired pending entries (in place). True when anything is still pending. */
export function prunePend(pend, now) {
  for (const k of ['add', 'gone']) for (const [id, v] of pend[k]) if (v.until <= now) pend[k].delete(id);
  return pend.add.size + pend.gone.size > 0;
}

/** In-flight key of a write: one per programme (record) or per recording id (stop / cancel / extend). */
export const busyKey = (b) => (b && b.id != null ? `id:${b.id}` : `ch:${Number(b?.ch)}:${b?.start ?? 'now'}`);

/** marks -> Map ch -> marks sorted by start (one build per change; a cell lookup reads one short list). Channel
 *  ids are numbers on both sides (a string id from a route / tile must still hit: Number() on index and lookup). */
export function indexMarks(list) {
  const idx = new Map();
  for (const m of list || []) {
    const ch = Number(m.ch);
    let a = idx.get(ch);
    if (!a) idx.set(ch, (a = []));
    a.push(m);
  }
  for (const a of idx.values()) a.sort((x, y) => x.s - y.s);
  return idx;
}

/** The mark covering cell [s, e) of channel ch by at least OVERLAP (or the whole cell when shorter), or null. */
export function markFor(idx, ch, s, e) {
  const a = idx?.get(Number(ch));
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
  for (const m of idx?.get(Number(ch)) || []) if (m.s <= t && t < m.e) return m;
  return null;
}

/** ms until the next mark starts or ends (the REC dot / guide marks turn then), Infinity = none ahead. */
export function nextEdge(list, now) {
  let w = Infinity;
  for (const m of list || []) {
    const t = m.s > now ? m.s : m.e > now ? m.e : Infinity;
    if (t - now < w) w = t - now;
  }
  return w;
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

// ---------- dev104 S8 disk guard ----------
// The server refuses a new recording / series rule / extend below the dvrMinFreeGb setting with 409 {error:
// 'disk_low', free_gb, min_gb}; the disk dialog (kind 'disk', Cancel default) re-sends with confirm_disk: true.
/** A call() answer is the disk guard's refusal. */
export const isDiskLow = (r) => !!r && r.status === 409 && r.d?.error === 'disk_low';
/** GB for display: 1 decimal below 100, whole above, '–' when unknown. */
export const fmtGb = (x) => (Number.isFinite(x) ? (x >= 100 ? String(Math.round(x)) : x.toFixed(1)) : '–');
/** 409 disk_low body -> {free, min} for the dialog / toast text. */
export const diskInfo = (d) => ({ free: fmtGb(d?.free_gb), min: Number.isFinite(d?.min_gb) ? String(d.min_gb) : '–' });
/** /api/dvr/status or /api/dvr/recordings body: free space below the warning threshold (old server: never). */
export const diskWarn = (d) => d?.low === true;

// ---------- dev99 S4 playback ----------
export const REC_DONE = ['completed', 'stopped', 'interrupted']; // with a file: plays (server flag `play`)
/** A recordings list item can be played now: in progress, or finished with a file. */
export const recPlayable = (it) => !!it && (it.status === 'recording' || (REC_DONE.includes(it.status) && it.play !== false));
/** Hash of the recording player (full page, VodPlayer kind 'rec'). */
export const recHash = (id) => `#/vod/rec/${Number(id)}/play`;

// ---------- dev103 S7 series rules ----------
// Guide header X-Zapp-Dvr-Rules: [[title, ch or 0, id, mode, title_mode], ...] (absent = keep what we have).
/** Header text -> [{title, ch, id, mode, tm}], or null when absent / junk. */
export function parseRules(h) {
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
    if (Array.isArray(m) && typeof m[0] === 'string' && m[0] && Number.isInteger(m[1]) && typeof m[2] === 'string')
      out.push({ title: m[0], ch: m[1], id: m[2], mode: m[3] === 'new' ? 'new' : 'all', tm: m[4] === 'contains' ? 'contains' : 'exact' });
  return out;
}
/** GET /api/dvr/rules items -> the same shape. */
export const rulesOfItems = (items) =>
  (Array.isArray(items) ? items : []).filter((r) => r && r.id && r.title && !r.desc).map((r) => ({ title: r.title, ch: r.ch || 0, id: r.id, mode: r.mode, tm: r.title_mode === 'contains' ? 'contains' : 'exact' }));

const fold = (s) => String(s || '').trim().toLowerCase();
/** The rule recording this programme title on channel ch (exact: same title, any case; contains: part of it), or
 *  null. Rules pinned to another channel do not count; ch 0 = every channel. */
export function ruleFor(rules, title, ch) {
  const t = fold(title);
  if (!t || !Array.isArray(rules)) return null;
  for (const r of rules) {
    if (r.ch && Number(ch) !== r.ch) continue;
    const a = fold(r.title);
    if (r.tm === 'contains' ? t.includes(a) : t === a) return r;
  }
  return null;
}
/** A guide programme can start a series: it has a title (gaps / "no information" cells cannot). */
export const seriesOk = (p) => !!p && !p.none && fold(p.title).length > 0;

/** Rules after this browser's pending writes: added ones shown, removed ones hidden, until the server agrees. */
export function applyRulePend(list, pend, now) {
  let out = (list || []).filter((r) => !(pend.gone.get(r.id)?.until > now));
  for (const [id, r] of pend.add) if (r.until > now && !out.some((x) => x.id === id)) out = [...out, r];
  return out;
}

// ---------- dev105 slot ask answer order ----------
/** POST the answer first; only an accepted allow closes the viewer's tiles (close()). A 404 / expired / failed
 *  answer keeps the stream and says why: -> 'ok' | 'gone' | 'err'. */
export async function answerSteps(choice, post, close) {
  const r = await post();
  if (!r || !r.ok) return r && (r.status === 404 || r.status === 410) ? 'gone' : 'err';
  if (choice === 'allow') close();
  return 'ok';
}

/** A Set kept to its newest n entries (insertion order): the ask dialog's "seen" keys. */
export function seenAdd(set, key, n = 50) {
  set.add(key);
  while (set.size > n) set.delete(set.values().next().value);
  return set;
}

