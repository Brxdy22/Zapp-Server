// Download for later: the list (/api/vod/downloads), asked when a page that shows it opens; polled every 3 s only
// while such a page is mounted, visible and something is queued or running. Cache off: enabled false, nothing shows.
import { apiOf, active, find, stateText } from './dl.js';
import { t } from './i18n.svelte.js';
import { openActs } from './watch.svelte.js';

export const DL = $state({ enabled: false, items: [], msg: '' });
let watchers = 0;
let timer = 0;

export async function loadDl() {
  try {
    const r = await fetch('/api/vod/downloads');
    if (!r.ok) return;
    const j = await r.json();
    DL.enabled = !!j.enabled;
    DL.items = j.items || [];
  } catch {
    /* offline: keep what we have */
  }
}

function tick() {
  clearTimeout(timer);
  if (!watchers) return;
  timer = setTimeout(async () => {
    if (!document.hidden && active(DL.items)) await loadDl();
    tick();
  }, 3000);
}

/** For an $effect: load now, poll until the cleanup. */
export function watchDl() {
  watchers++;
  loadDl().then(tick);
  return () => {
    if (!--watchers) clearTimeout(timer);
  };
}

async function send(kind, id, method) {
  DL.msg = '';
  try {
    const r = await fetch(apiOf(kind, id), { method });
    if (!r.ok) DL.msg = (await r.json().catch(() => ({}))).message || t('title.dlError');
  } catch {
    DL.msg = t('title.dlError');
  }
  await loadDl();
  tick();
}
export const saveDl = (kind, id) => send(kind, id, 'POST');
export const removeDl = (kind, id) => send(kind, id, 'DELETE');

/** Menu entries of a title: download / retry, or remove (the menu is the confirm step). [] when the cache is off. */
export function dlItems(kind, id) {
  if (!DL.enabled) return [];
  const it = find(DL.items, kind, id);
  const out = [];
  if (!it || it.state === 'failed') out.push({ label: t(it ? 'title.dlRetry' : 'title.dlSave'), run: () => saveDl(kind, id) });
  if (it) out.push({ label: t('title.dlRemove'), run: () => removeDl(kind, id) });
  return out;
}

/** The one button: nothing saved = queue it; anything else = the menu (remove / retry). */
export function dlPress(el, kind, id) {
  if (!find(DL.items, kind, id)) return saveDl(kind, id);
  openActs(el, dlItems(kind, id), el);
}

export const dlLabel = (it) => t(...stateText(it));
