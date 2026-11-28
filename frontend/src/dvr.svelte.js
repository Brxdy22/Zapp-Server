// dev97 DVR S3: guide markers, schedule actions (Guide menu, live player), the consent dialogs and the slot ask
// reads. Small on purpose (main bundle): the dialog itself is a lazy chunk (DvrDialog.svelte, strings 'dvr').
// Nothing runs while no recording is scheduled: markers arrive with the guide fetch (header), the ask reads start
// only while a player is open AND a start is within 5 min (one timer to that moment, then every 15 s), never else.
// DV.ok is false for kid profiles (the server sends no markers) and while the DVR is unreachable: all hidden.
import { parseMarks, marksOfItems, indexMarks, markFor, markAt, asksDue, asksWait, asksFor, ASK_POLL } from './dvrcore.js';
import { T, P, closeTile, exit } from './player.svelte.js';

export const DV = $state({ ok: false, ver: 0, dlg: null, n: 0, msg: null });
let list = [];
let idx = new Map();

function set(m) {
  list = m;
  idx = indexMarks(m);
  DV.ver++;
  plan();
}

/** Every /api/guide answer: its X-Zapp-Dvr header (absent = DVR hidden). */
export function fromGuide(r) {
  const m = parseMarks(r?.headers?.get?.('x-zapp-dvr'));
  if (m === null) {
    if (DV.ok) (DV.ok = false), set([]);
    return;
  }
  DV.ok = true;
  set(m);
}

/** Red dot of a guide cell (reactive on the marker version; no marks = one Map miss). */
export function recMark(ch, s, e) {
  DV.ver;
  return DV.ok ? markFor(idx, ch, s, e) : null;
}
/** Recording (or about to) on channel ch now: the live player's red dot, Extend / Stop. */
export function recNow(ch) {
  DV.ver;
  return DV.ok && ch != null ? markAt(idx, ch, Date.now()) : null;
}

async function call(method, url, body) {
  try {
    const r = await fetch(url, {
      method,
      headers: body ? { 'Content-Type': 'application/json' } : undefined,
      body: body ? JSON.stringify(body) : undefined,
    });
    let d = null;
    try {
      d = await r.json();
    } catch {}
    return { ok: r.ok, status: r.status, d };
  } catch {
    return { ok: false, status: 0, d: null };
  }
}

let msgT = 0;
function flash(key, vars = {}) {
  DV.msg = { key, vars };
  clearTimeout(msgT);
  msgT = setTimeout(() => (DV.msg = null), 4000);
}

/** Fresh markers after a write (the server re-read its list already). */
async function refresh() {
  const r = await call('GET', '/api/dvr/recordings');
  if (r.ok && Array.isArray(r.d?.items)) set(marksOfItems(r.d.items));
}

function after(r, okKey, vars) {
  if (r.ok) {
    flash(okKey, vars);
    refresh();
    return 'ok';
  }
  flash('dvr.toast.failed', { error: r.d?.error || (r.status ? `HTTP ${r.status}` : '-') });
  return 'err';
}

function openDlg(kind, data) {
  DV.dlg = { kind, data, n: ++DV.n };
}

/** Schedule: Guide programme {ch, start, end, program, title} or live {ch, title} (server: now to programme end).
 *  A slot conflict opens the confirm dialog (default focus Cancel); nothing is created until it says Record. */
export async function record(body) {
  const { title, ...b } = body;
  const r = await call('POST', '/api/dvr/record', b);
  if (r.status === 409 && r.d?.conflict) {
    openDlg('conflict', { conflict: r.d.conflict, body: b, title });
    return 'conflict';
  }
  return after(r, 'dvr.toast.scheduled', { title: title || '' });
}
export const recordAnyway = (body) => call('POST', '/api/dvr/record', { ...body, confirm: true }).then((r) => after(r, 'dvr.toast.scheduled', { title: '' }));
export const stopRec = (id) => call('POST', `/api/dvr/${id}/stop`).then((r) => after(r, 'dvr.toast.stopped'));
export const extendRec = (id, m = 30) => call('POST', `/api/dvr/${id}/extend`, { extra_minutes: m }).then((r) => after(r, 'dvr.toast.extended', { n: m }));
export const cancelRec = (id) => call('DELETE', `/api/dvr/${id}`).then((r) => after(r, 'dvr.toast.cancelled'));

/** A programme cell -> record() body. */
export function progBody(ch, p) {
  return {
    ch: ch.id,
    start: Math.floor(p.s / 1000),
    end: Math.floor(p.e / 1000),
    title: p.title,
    program: { title: p.title, description: p.description || '', start_time: new Date(p.s).toISOString(), end_time: new Date(p.e).toISOString() },
  };
}

// ---------- slot asks (T-90 s consent) ----------
let open = false;
let timer = 0;
const seen = new Set();

/** Player.svelte: a player is open (or not). */
export function askWatch(on) {
  open = !!on;
  plan();
}
function plan(delay = 0) {
  clearTimeout(timer);
  timer = 0;
  if (!open || !DV.ok) return;
  const w = asksWait(list, Date.now());
  if (w === Infinity) return; // nothing scheduled: no timer, no read
  timer = setTimeout(wake, w === 0 ? delay : w);
}
async function wake() {
  timer = 0;
  if (!asksDue(list, Date.now())) return plan();
  if (!DV.dlg && !document.hidden) await readAsks();
  plan(ASK_POLL);
}
async function readAsks() {
  const r = await call('GET', '/api/dvr/asks');
  if (!r.ok || DV.dlg) return;
  const a = asksFor(r.d?.asks, T.map((t) => t.ch?.id)).find((x) => !seen.has(`${x.rec}:${x.expires}`));
  if (!a) return;
  seen.add(`${a.rec}:${a.expires}`);
  openDlg('ask', a);
}

/** The viewer's answer. allow: this player's tiles on the asked channels close first (so they do not reopen the
 *  slot), then the server stops the job. skip: the server moves the recording. A dialog that runs out sends
 *  nothing (the server skips by itself): allow is only ever sent from the Allow button. */
export async function answerAsk(a, choice) {
  if (choice !== 'allow' && choice !== 'skip') return;
  const vic = new Set(a.victims || []);
  const ch = T.find((t) => t.ch && vic.has(t.ch.id))?.ch.id;
  if (choice === 'allow') {
    const on = T.map((t, i) => (t.ch ? i : -1)).filter((i) => i >= 0);
    const hit = on.filter((i) => vic.has(T[i].ch.id));
    if (hit.length && hit.length === on.length) exit();
    else for (const i of hit.reverse()) closeTile(i);
  }
  const r = await call('POST', `/api/dvr/asks/${a.rec}`, ch ? { answer: choice, ch } : { answer: choice });
  if (r.ok) {
    flash(choice === 'allow' ? 'dvr.toast.allowed' : 'dvr.toast.skipped', { title: a.title || '' });
    refresh();
  }
}
export const closeDlg = () => (DV.dlg = null);
export const playerOpen = () => !P.off && !!P.ch;
