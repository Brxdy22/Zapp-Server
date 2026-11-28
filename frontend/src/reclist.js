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
