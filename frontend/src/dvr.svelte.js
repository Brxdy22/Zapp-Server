// dev97 DVR S3: guide markers, schedule actions (Guide menu, live player), the consent dialogs and the slot ask
// reads. Small on purpose (main bundle): the dialog itself is a lazy chunk (DvrDialog.svelte, strings 'dvr').
// Nothing runs while no recording is scheduled: markers arrive with the guide fetch (header), the ask reads start
// only while a player is open AND a start is within 5 min (one timer to that moment, then every 15 s), never else.
// DV.ok is false for kid profiles (the server sends no markers) and while the DVR is unreachable: all hidden.
import { parseMarks, marksOfItems, markOfItem, indexMarks, markFor, markAt, asksDue, asksWait, asksFor, ASK_POLL, nextEdge } from './dvrcore.js';
import { applyPend, prunePend, busyKey, PEND_MS, recPlayable } from './dvrcore.js';
import { parseRules, rulesOfItems, ruleFor, applyRulePend, isDiskLow, diskInfo, answerSteps, seenAdd } from './dvrcore.js';
import { play as playVod, seed } from './vod.svelte.js';
import { T, P, closeTile, exit, tileVid } from './player.svelte.js';

export const DV = $state({ ok: false, ver: 0, dlg: null, n: 0, msg: null, busy: 0 });
let base = []; // the server's marks (guide header / recordings list)
let list = []; // base + this browser's pending writes (what the UI shows)
let idx = new Map();
const pend = { add: new Map(), gone: new Map() }; // dev98 optimistic marks (dvrcore applyPend)
let pendT = 0;
let edgeT = 0;

function set(m) {
  base = m;
  show();
}
function show() {
  const now = Date.now();
  const any = prunePend(pend, now);
  list = any ? applyPend(base, pend, now) : base;
  idx = indexMarks(list);
  DV.ver++;
  plan();
  edge();
  clearTimeout(pendT);
  pendT = any ? setTimeout(show, PEND_MS + 100) : 0; // one timer only while something is pending
}
// One timer to the next mark start / end: the live player's REC dot (recNow reads the clock) follows it then
function edge() {
  clearTimeout(edgeT);
  const w = nextEdge(list, Date.now());
  edgeT = w === Infinity ? 0 : setTimeout(() => (DV.ver++, edge()), Math.min(w + 250, 2 ** 31 - 1));
}
const until = () => Date.now() + PEND_MS;
function pendAdd(m) {
  if (!m) return;
  pend.gone.delete(m.id);
  pend.add.set(m.id, { ...m, until: until() });
  show();
}
function pendGone(id) {
  pend.add.delete(id);
  pend.gone.set(id, { until: until() });
  show();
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
  // dev105: a cut rules header (too many rules for ~4 KB of headers) carries the whole list's tag: read
  // GET /api/dvr/rules once per tag and keep that memo (never the cut header over it)
  const more = r?.headers?.get?.('x-zapp-dvr-rules-more');
  if (more) {
    if (more !== rulesMore) (rulesMore = more), fetchRules(more);
    return;
  }
  rulesMore = '';
  const rs = parseRules(r?.headers?.get?.('x-zapp-dvr-rules')); // dev103: absent = keep the memo we have
  if (rs) setRules(rs);
}
let rulesMore = '';
async function fetchRules(tag) {
  try {
    const r = await fetch('/api/dvr/rules');
    const d = r.ok ? await r.json() : null;
    if (tag === rulesMore && Array.isArray(d?.rules)) setRules(d.rules);
    else if (tag === rulesMore) rulesMore = ''; // failed: try again on the next guide answer
  } catch {
    if (tag === rulesMore) rulesMore = '';
  }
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

/** Fresh markers after a write (the server re-read its list already; pending marks cover a lagging row). */
async function refresh() {
  const r = await call('GET', '/api/dvr/recordings');
  if (r.ok && Array.isArray(r.d?.items)) set(marksOfItems(r.d.items));
}

function failed(r) {
  flash('dvr.toast.failed', { error: r.d?.error || (r.status ? `HTTP ${r.status}` : '-') });
  return 'err';
}

function openDlg(kind, data) {
  DV.dlg = { kind, data, n: ++DV.n };
}

// dev98 in-flight guard: one write per programme / recording at a time. A second click while the first is on its
// way does nothing but show "Saving" again (dev97 had none: two clicks = two recordings).
const busy = new Set();
async function guarded(key, fn) {
  flash('dvr.toast.saving'); // at once, before any network: the click always answers
  if (busy.has(key)) return 'busy';
  busy.add(key);
  DV.busy++;
  try {
    return await fn();
  } finally {
    busy.delete(key);
    DV.busy--;
  }
}
/** True while a write for this programme / recording is on its way (buttons can show it). */
export const isBusy = (b) => (DV.busy, busy.has(busyKey(b)));

function created(r, title) {
  if (!r.ok) return failed(r);
  const it = r.d?.item;
  pendAdd(markOfItem(it)); // the cell / dot / menu change now, not at the next list read
  flash(r.d?.existing ? 'dvr.toast.already' : 'dvr.toast.scheduled', { title: title || it?.title || '' });
  refresh();
  return r.d?.existing ? 'existing' : 'ok';
}

/** Schedule: Guide programme {ch, start, end, program, title} or live {ch, title} (server: now to programme end).
 *  A slot conflict opens the confirm dialog (default focus Cancel); nothing is created until it says Record.
 *  The server answers an already scheduled / recording window with that row (existing: true), never a duplicate. */
export function record(body) {
  const { title, ...b } = body;
  return guarded(busyKey(b), async () => {
    const r = await call('POST', '/api/dvr/record', b);
    if (isDiskLow(r)) {
      // dev104 S8: below the minimum free space: ask first (Cancel default); "Record anyway" re-sends confirm_disk
      DV.msg = null;
      openDlg('disk', { ...diskInfo(r.d), body: b, title });
      return 'disk';
    }
    if (r.status === 409 && r.d?.conflict) {
      DV.msg = null;
      openDlg('conflict', { conflict: r.d.conflict, body: b, title });
      return 'conflict';
    }
    return created(r, title);
  });
}
export const recordAnyway = (body) =>
  guarded(busyKey(body), async () => created(await call('POST', '/api/dvr/record', { ...body, confirm: true }), ''));

function changed(r, okKey, vars, pendFn) {
  if (!r.ok) return failed(r);
  pendFn();
  flash(okKey, vars);
  refresh();
  return 'ok';
}
export const stopRec = (id) =>
  guarded(busyKey({ id }), async () => changed(await call('POST', `/api/dvr/${id}/stop`), 'dvr.toast.stopped', {}, () => pendGone(id)));
export const cancelRec = (id) =>
  guarded(busyKey({ id }), async () => changed(await call('DELETE', `/api/dvr/${id}`), 'dvr.toast.cancelled', {}, () => pendGone(id)));
export const extendRec = (id, m = 30) =>
  guarded(busyKey({ id }), async () => {
    const r = await call('POST', `/api/dvr/${id}/extend`, { extra_minutes: m });
    if (isDiskLow(r)) return flash('dvr.toast.extendDisk', diskInfo(r.d)), 'disk'; // dev104: the recording goes on as is
    return changed(r, 'dvr.toast.extended', { n: m }, () => {
      const cur = list.find((x) => x.id === id);
      if (cur) pendAdd({ ...cur, e: cur.e + m * 60000 });
    });
  });

// dev100 S5 (Recordings page): delete a finished recording (Dispatcharr removes its file) and the kid OK mark
export const deleteRec = (id) =>
  guarded(busyKey({ id }), async () => changed(await call('DELETE', `/api/dvr/${id}`), 'dvr.toast.deleted', {}, () => pendGone(id)));
// dev106: the server refuses the mark while recording / once finished (409 reason): a clear toast, list re-read
const KID_NO = { recording: 'dvr.toast.kidRecording', finished: 'dvr.toast.kidFinished' };
export const kidRec = (id, on) =>
  guarded(busyKey({ id }), async () => {
    const r = await call('PATCH', `/api/dvr/${id}/kid`, { kid_ok: !!on });
    const no = r.status === 409 && KID_NO[r.d?.reason];
    if (no) return flash(no), refresh(), 'refused';
    return changed(r, on ? 'dvr.toast.kidOn' : 'dvr.toast.kidOff', {}, () => {});
  });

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

let askTag = 0; // newest slot ask seen on the status poll (data.svelte.js 'zappask'), its time
let askAt = 0;
/** Player.svelte: a player is open (or not). */
export function askWatch(on) {
  open = !!on;
  plan();
  if (open && Date.now() - askAt < 60e3 && !DV.dlg) readAsks(); // an ask came up just before this player opened
}
// The status poll carries the newest open ask's tag: a player away from the guide (stale or no markers) still reads
// GET /api/dvr/asks, once per new ask, no poll of its own.
addEventListener('zappask', (e) => {
  const tag = +e.detail || 0;
  if (!tag || tag === askTag) return;
  askTag = tag;
  askAt = Date.now();
  if (open && !DV.dlg && !document.hidden) readAsks();
});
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
  seenAdd(seen, `${a.rec}:${a.expires}`); // dev105: bounded (newest 50)
  openDlg('ask', a);
}

/** The viewer's answer. dev105: the answer is POSTed first; only when the server took it does allow close this
 *  player's tiles on the asked channels (the server stops the job). A 404 (ran out / answered elsewhere) or a failed
 *  POST keeps the stream and says so. skip: the server moves the recording. A dialog that runs out sends nothing
 *  (the server skips by itself): allow is only ever sent from the Allow button. */
export async function answerAsk(a, choice) {
  if (choice !== 'allow' && choice !== 'skip') return;
  const vic = new Set(a.victims || []);
  const ti = T.findIndex((t) => t.ch && vic.has(t.ch.id));
  const ch = ti >= 0 ? T[ti].ch.id : undefined;
  let r = null;
  const res = await answerSteps(
    choice,
    async () => (r = await call('POST', `/api/dvr/asks/${a.rec}`, ch ? { answer: choice, ch, v: tileVid(ti) } : { answer: choice })),
    () => {
      const on = T.map((t, i) => (t.ch ? i : -1)).filter((i) => i >= 0);
      const hit = on.filter((i) => vic.has(T[i].ch.id));
      if (hit.length && hit.length === on.length) exit();
      else for (const i of hit.reverse()) closeTile(i);
    },
  );
  if (res === 'ok') {
    flash(choice === 'allow' ? 'dvr.toast.allowed' : 'dvr.toast.skipped', { title: a.title || '' });
    refresh();
  } else if (res === 'gone') flash('dvr.toast.askGone');
  else flash('dvr.toast.askFailed', { error: r?.d?.error || (r?.status ? `HTTP ${r.status}` : '-') });
}
export const closeDlg = () => (DV.dlg = null);

/** Svelte action for the toast's host (App.svelte): while a player stage is in native full screen (which hides
 *  everything outside it) the host moves into it, after that back to its own place. A full-screen <video> cannot
 *  hold children: the host stays home then. */
export function fsHost(node) {
  const mark = document.createComment('dvrmsg');
  node.before(mark);
  const go = () => {
    const f = document.fullscreenElement;
    if (f && f.tagName !== 'VIDEO') {
      if (node.parentNode !== f) f.appendChild(node);
    } else if (node.previousSibling !== mark) mark.after(node);
  };
  document.addEventListener('fullscreenchange', go);
  go();
  return {
    destroy() {
      document.removeEventListener('fullscreenchange', go);
      if (node.previousSibling !== mark) mark.after(node);
      mark.remove();
    },
  };
}

/** dev99 S4: play one recording in the VOD player (finished: remux from its file; in progress: its live HLS from the
 *  start, Live button for the edge). Resumes a saved spot unless fromStart. The Recordings page (S5) calls this.
 *  false: nothing to play (scheduled / failed / no file). */
export function playRec(item, fromStart = false) {
  if (!recPlayable(item)) return false;
  seed.set(`rec:${item.id}`, { name: item.sub ? `${item.title} · ${item.sub}` : item.title });
  playVod('rec', item.id, fromStart);
  return true;
}

// ---------- dev103 S7 series rules ----------
// The guide menu needs "is there a rule for this title?" at once: a memo from the guide header (X-Zapp-Dvr-Rules)
// or the Recordings page's list read, plus this browser's pending writes. No timer, no polling of its own.
let rbase = [];
let rules = [];
const rpend = { add: new Map(), gone: new Map() };
function rshow() {
  const now = Date.now();
  for (const m of [rpend.add, rpend.gone]) for (const [k, v] of m) if (!(v.until > now)) m.delete(k);
  rules = rpend.add.size || rpend.gone.size ? applyRulePend(rbase, rpend, now) : rbase;
  DV.ver++;
}
/** The rule list as the server knows it (guide header or GET /api/dvr/rules items). */
export function setRules(list) {
  rbase = list && list[0] && 'title_mode' in list[0] ? rulesOfItems(list) : list || [];
  rshow();
}
/** The rule that records this title on channel ch (guide menu: "Stop recording series"), or null. */
export function ruleOf(title, ch) {
  DV.ver;
  return DV.ok ? ruleFor(rules, title, ch) : null;
}

/** Open the Record series dialog: {title?, ch, channel?} (no title: the player; the server says what is on now),
 *  or {stop: rule, title} for "Stop recording series". */
export const openSeries = (data) => {
  DV.msg = null;
  openDlg('series', data);
};

// writes + preview live in the lazy dvrrules.js (only the dialog and the Recordings page use them)
function rpAdd(it) {
  rpend.gone.delete(it.id);
  rpend.add.set(it.id, { title: it.title, ch: it.ch || 0, id: it.id, mode: it.mode, tm: it.title_mode === 'contains' ? 'contains' : 'exact', until: until() });
  rshow();
}
function rpGone(id) {
  rpend.add.delete(id);
  rpend.gone.set(id, { until: until() });
  rshow();
}
export const _dv = { call, guarded, failed, flash, refresh, rpAdd, rpGone, busy, openDlg };
