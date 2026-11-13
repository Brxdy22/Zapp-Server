// EPG reminders per profile, in localStorage zapp.reminders[.p<id>] (synced across tabs by the storage event).
// Set from the Guide (details button or R). The timer + notification code is lazy (remind-run.js), started
// by c3-idle.svelte.js or by the first reminder set in this page.
import { sfx } from './profiles.svelte.js';
import { readRems, toggleRem, remOk, remKey } from './c3-core.js';

const KEY = `zapp.reminders${sfx}`;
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
export const startReminders = kick;

export function setRems(list, save = true) {
  RM.list = list;
  if (!save) return;
  try {
    if (list.length) localStorage.setItem(KEY, JSON.stringify(list));
    else localStorage.removeItem(KEY);
  } catch {}
}

addEventListener('storage', (e) => {
  if (e.key !== KEY) return;
  setRems(read(), false);
  if (run) run.schedule();
});

/** Toggle the reminder for prog ({ title, s, e, none? } in ms) on channel ch. False when not possible. */
export function toggleReminder(ch, prog) {
  if (!ch || !remOk(prog, Date.now())) return false;
  const adding = !hasRem(ch.id, prog.s);
  setRems(toggleRem(RM.list, ch, prog));
  // first reminder: ask for notifications now, inside the click / key press (browsers need a user gesture)
  if (adding && typeof Notification !== 'undefined' && Notification.permission === 'default') {
    try {
      Notification.requestPermission().catch?.(() => {});
    } catch {}
  }
  kick();
  return true;
}

export function removeReminder(k) {
  setRems(RM.list.filter((r) => r.k !== k));
  kick();
}
