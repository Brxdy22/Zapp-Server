// dev100 DVR S5: the Recordings page's pure logic (lazy: only Recordings.svelte imports it). Rows of
// GET /api/dvr/recordings -> three groups, the card's text bits, optimistic edits. No DOM, no fetch.
import { REC_DONE } from './dvrcore.js';

export const CAP = 50; // cards per group before "More" (+CAP each)
export const TICK_MS = 15000; // progress bars move while something records (one timer, only then)
const DONE = new Set([...REC_DONE, 'failed']);
// Delete (removes the file via Dispatcharr) for finished rows; Cancel is for scheduled ones
export const canDelete = (it) => DONE.has(it?.status);
export const canCancel = (it) => it?.status === 'scheduled';
export const canStop = (it) => it?.status === 'recording';

/** ms until a scheduled item starts or a recording one ends (the page re-reads its list then), Infinity = none. */
export function nextFlip(items, now) {
  let w = Infinity;
  for (const it of items || []) {
    const t = it?.status === 'scheduled' ? it.start : it?.status === 'recording' ? it.end : 0;
    if (t > 0 && t * 1000 > now - 60000) w = Math.min(w, Math.max(0, t * 1000 - now));
  }
  return w;
}

/** items -> { live, done, sched }: in progress (oldest start first), recorded (newest first), scheduled (soonest
 *  first). Unknown statuses count as recorded (they have a past window). One pass + three small sorts. */
export function group(items) {
  const live = [];
  const done = [];
  const sched = [];
  for (const it of items || []) {
    if (!it || it.id == null) continue;
    if (it.status === 'recording') live.push(it);
    else if (it.status === 'scheduled') sched.push(it);
    else done.push(it);
  }
  const by = (k, dir) => (a, b) => dir * ((a[k] || 0) - (b[k] || 0)) || b.id - a.id;
  live.sort(by('start', 1));
  done.sort(by('start', -1));
  sched.sort(by('start', 1));
  return { live, done, sched };
}

/** 0..1, from the window and now (the server's value is as old as its 10 s list). */
export function progressOf(it, now) {
  if (it.status === 'completed') return 1;
  if (it.status !== 'recording' || !(it.end > it.start)) return it.progress || 0;
  return Math.min(1, Math.max(0, (now / 1000 - it.start) / (it.end - it.start)));
}

/** Bytes -> "1.2 GB" / "830 MB" / '' (none). */
export function fmtSize(b) {
  if (!(b > 0)) return '';
  if (b >= 1e9) return `${(b / 1e9).toFixed(b >= 1e10 ? 0 : 1)} GB`;
  if (b >= 1e6) return `${Math.round(b / 1e6)} MB`;
  return `${Math.max(1, Math.round(b / 1e3))} KB`;
}

/** Window -> { day, span, mins }: "Sat 28 Nov", "20:00 - 21:30", 90. Formatters made once per page. */
export function fmtMaker(locale) {
  const day = new Intl.DateTimeFormat(locale, { weekday: 'short', day: 'numeric', month: 'short' });
  const hm = new Intl.DateTimeFormat(locale, { hour: '2-digit', minute: '2-digit' });
  return (it) => {
    if (!it.start) return { day: '', span: '', mins: 0 };
    const s = new Date(it.start * 1000);
    const e = it.end ? new Date(it.end * 1000) : null;
    return { day: day.format(s), span: e ? `${hm.format(s)} - ${hm.format(e)}` : hm.format(s), mins: e ? Math.round((it.end - it.start) / 60) : 0 };
  };
}

// ---------- dev101 S6: TV focus (pure; the page does the DOM part) ----------
export const KEYS = ['live', 'done', 'sched']; // group order on the page (top to bottom)

/** The card ids on screen, top to bottom / left to right: each group capped (cap = { live, done, sched }). */
export function order(g, cap) {
  const out = [];
  for (const k of KEYS) for (const it of (g?.[k] || []).slice(0, cap?.[k] ?? CAP)) out.push(it.id);
  return out;
}

/** Card the focus goes to after card id leaves (delete / cancel): the next one in the same group, else the one
 *  before it in that group, else the first card of the next group below, else of a group above, else null (the
 *  page header). ids: order() before the edit, g: groups before the edit. */
export function nextFocus(g, cap, id) {
  const rows = KEYS.map((k) => (g?.[k] || []).slice(0, cap?.[k] ?? CAP).map((x) => x.id));
  const r = rows.findIndex((ids) => ids.includes(id));
  if (r < 0) return null;
  const ids = rows[r];
  const i = ids.indexOf(id);
  if (i + 1 < ids.length) return ids[i + 1];
  if (i > 0) return ids[i - 1];
  for (let j = r + 1; j < rows.length; j++) if (rows[j].length) return rows[j][0];
  for (let j = r - 1; j >= 0; j--) if (rows[j].length) return rows[j][0];
  return null;
}

/** The group key the page's first focus goes to: In progress, else Recorded, else Scheduled, else null (header). */
export const firstGroup = (g) => KEYS.find((k) => g?.[k]?.length) || null;

/** What OK on a card does: 'play' when it plays, else 'menu' (scheduled, failed, no file). */
export const okAct = (it, playable) => (playable ? 'play' : 'menu');

/** The card's action menu (TV hold OK / menu key, web right-click), in this order: Play, Stop, Cancel,
 *  Extend +30, Kids toggle, Delete. Kid profiles: Play only (the server refuses the rest). */
export function cardActs(it, playable, kid) {
  const out = [];
  if (playable) out.push('play');
  if (kid) return out;
  if (canStop(it)) out.push('stop');
  if (canCancel(it)) out.push('cancel');
  if (canStop(it)) out.push('extend');
  out.push(it?.kid_ok ? 'kidOff' : 'kidOn');
  if (canDelete(it)) out.push('delete');
  return out;
}

/** Optimistic edit of the page's own list (the server list follows on the next read). */
export function applyEdit(items, id, kind, arg) {
  if (kind === 'gone') return items.filter((x) => x.id !== id);
  return items.map((x) => {
    if (x.id !== id) return x;
    if (kind === 'stop') return { ...x, status: 'stopped', end: Math.min(x.end || Infinity, Math.floor(Date.now() / 1000)) };
    if (kind === 'extend') return { ...x, end: (x.end || 0) + arg * 60 };
    if (kind === 'kid') return { ...x, kid_ok: !!arg };
    return x;
  });
}

// ---------- dev103 S7: series rules row ----------
/** Focus after rule id leaves the Series rules row: the next card, else the one before, else null. */
export function ruleNextFocus(ids, id) {
  const i = ids.indexOf(id);
  if (i < 0) return null;
  return ids[i + 1] ?? ids[i - 1] ?? null;
}
