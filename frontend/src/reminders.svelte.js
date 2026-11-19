// EPG reminders per profile, in localStorage zapp.reminders[.p<id>] (synced across tabs by the storage event).
// Set from the Guide (details button or R). The timer + notification code is lazy (remind-run.js), started
// by c3-idle.svelte.js or by the first reminder set in this page.
// dev65: the Default profile's list also lives on the server (GET/POST /api/reminders), so its browsers and TVs
// share it and it syncs two-way with AerioTV through Dispatcharr. localStorage stays the instant copy (first
// paint, offline); each change is sent as an add / delete, and the server list replaces the local one on
// start, on focus and when the sync status says it changed (data.svelte.js -> remSync). Other profiles (and a
// 404: TV token on another profile) stay local only.
import { sfx, pid } from './profiles.svelte.js';
import { readRems, toggleRem, remOk, remKey, fromRows, toRow } from './c3-core.js';

const KEY = `zapp.reminders${sfx}`;
const SYNCED = 'zapp.remSynced'; // set once this browser's own list went up to the server
const read = () => {
  try {
    return readRems(JSON.parse(localStorage.getItem(KEY) || '[]'), Date.now());
  } catch {
    return [];
  }
};

class Rem {
  list = $state.raw(read());
  keys = $derived(new Set(this.list.map((r) => r.k)));
}
export const RM = new Rem();

export const hasRem = (chId, s) => RM.keys.has(remKey(chId, s));

let run = null; // remind-run.js once loaded
const kick = () => (run ? run.schedule() : import('./remind-run.js').then((m) => (run = m).schedule()));

export function setRems(list, save = true) {
  RM.list = list;
  if (!save) return;
  try {
    if (list.length) localStorage.setItem(KEY, JSON.stringify(list));
    else localStorage.removeItem(KEY);
  } catch {}
}

// ---------- server copy (Default profile) ----------
let srv = pid === 1; // false after a 404 (not the default profile on the server) for this page load
let rev = -1;
let busy = null;
const flag = (k) => {
  try {
    return localStorage.getItem(k);
  } catch {
    return null;
  }
};

function take(d) {
  if (!d || !Array.isArray(d.rows)) return;
  rev = d.rev;
  const next = fromRows(d.rows, RM.list, Date.now());
  if (JSON.stringify(next) !== JSON.stringify(RM.list)) setRems(next);
  if (next.length || run) kick();
}

async function call(body) {
  if (!srv) return null;
  try {
    const r = await fetch('/api/reminders', body ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : {});
    if (r.status === 404) srv = false;
    return r.ok ? await r.json() : null;
  } catch {
    return null; // offline: the local list stands, the next pull catches up
  }
}

/** Fresh server list (start, focus, sync rev change). The first time, this browser's own list goes up first. */
export function pullRems() {
  if (!srv || busy) return busy;
  busy = (async () => {
    let d = await call();
    if (d && !flag(SYNCED)) {
      const have = new Set(fromRows(d.rows, [], Date.now()).map((x) => x.k));
      const mine = RM.list.filter((x) => !have.has(x.k)).map(toRow);
      if (mine.length) d = (await call({ add: mine })) || d;
      try {
        localStorage.setItem(SYNCED, '1');
      } catch {}
    }
    take(d);
  })().finally(() => (busy = null));
  return busy;
}

/** data.svelte.js: the sync status "rem" counter (bumps when Dispatcharr brought reminder changes). */
export function remSync(r) {
  if (srv && r !== undefined && r !== rev && rev !== -1) pullRems();
}

const send = (body) => call(body).then((d) => d && take(d));

export function startReminders() {
  if (RM.list.length) kick(); // the timer chunk only when there is something to time
  if (srv) pullRems();
}

addEventListener('storage', (e) => {
  if (e.key !== KEY) return;
  setRems(read(), false);
  if (run) run.schedule();
});
document.addEventListener('visibilitychange', () => !document.hidden && srv && rev !== -1 && pullRems());

/** Toggle the reminder for prog ({ title, s, e, none? } in ms) on channel ch. False when not possible. */
export function toggleReminder(ch, prog) {
  if (!ch || !remOk(prog, Date.now())) return false;
  const k = remKey(ch.id, prog.s);
  const adding = !hasRem(ch.id, prog.s);
  const list = toggleRem(RM.list, ch, prog);
  setRems(list);
  // first reminder: ask for notifications now, inside the click / key press (browsers need a user gesture)
  if (adding && typeof Notification !== 'undefined' && Notification.permission === 'default') {
    try {
      Notification.requestPermission().catch?.(() => {});
    } catch {}
  }
  kick();
  if (srv) {
    const x = list.find((r) => r.k === k);
    send(adding ? (x ? { add: [toRow(x)] } : null) : { del: [`${ch.id}:${Math.floor(prog.s / 1000)}`] });
  }
  return true;
}

/** Drop reminders by key (Settings remove, or fired: remind-run.js), on every device of the profile. */
export function dropRems(ks) {
  if (!ks.length) return;
  const gone = new Set(ks);
  setRems(RM.list.filter((r) => !gone.has(r.k)));
  if (srv) send({ del: ks.map((k) => { const [c, s] = k.split(':'); return `${c}:${Math.floor(Number(s) / 1000)}`; }) });
}

export function removeReminder(k) {
  dropRems([k]);
  kick();
}
