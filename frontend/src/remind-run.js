// Reminder timer (lazy chunk): one setTimeout to the next due reminder, re-armed on change and when the tab
// shows again (background timers may run late). Fires a browser notification (when allowed) plus an in-page
// toast, then drops the reminder. Works while a Zapp tab or the installed app is open.
import { mount } from 'svelte';
import { RM, dropRems } from './reminders.svelte.js';
import { splitDue } from './c3-core.js';
import { t, need } from './i18n.svelte.js';
import { time } from './time.js';

let timer = 0;
const MAX_WAIT = 2 ** 31 - 1;

export function schedule() {
  clearTimeout(timer);
  timer = 0;
  const now = Date.now();
  const { due, keep, next } = splitDue(RM.list, now);
  if (keep.length !== RM.list.length) {
    const left = new Set(keep.map((r) => r.k));
    dropRems(RM.list.filter((r) => !left.has(r.k)).map((r) => r.k)); // fired / over: gone on every device too
  }
  due.forEach(fire);
  if (next != null) timer = setTimeout(schedule, Math.min(MAX_WAIT, Math.max(1000, next - now)));
}

document.addEventListener('visibilitychange', () => !document.hidden && schedule());

const text = (r) =>
  r.s <= Date.now() ? t('reminders.startsNow', { channel: r.name }) : t('reminders.starts', { time: time(r.s), channel: r.name });

async function notify(r) {
  if (typeof Notification === 'undefined' || Notification.permission !== 'granted') return;
  const title = r.title || r.name;
  const opts = { body: text(r), tag: 'zapp-rem-' + r.k, icon: '/icons/icon-192.png', data: { hash: `#/live/${r.ch}` } };
  try {
    // installed app / Android: notifications go through the service worker (click handled in sw.js)
    const reg = await navigator.serviceWorker?.getRegistration();
    if (reg?.showNotification) return void (await reg.showNotification(title, opts));
  } catch {}
  try {
    const n = new Notification(title, opts);
    n.onclick = () => {
      focus();
      location.hash = opts.data.hash;
      n.close();
    };
  } catch {}
}

let toasts = null; // mounted RemindToast exports
let toastP = null;
function toast(r) {
  if (toasts) return toasts.add({ ...r, text: text(r) });
  toastP ||= import('./RemindToast.svelte').then((M) => {
    const target = document.createElement('div');
    document.body.appendChild(target);
    toasts = mount(M.default, { target });
  });
  toastP.then(() => toasts.add({ ...r, text: text(r) }));
}

const strings = need('reminders'); // English reminder texts (lazy chunk), in before the first text(r)
function fire(r) {
  strings.then(() => {
    notify(r);
    toast(r);
  });
}
