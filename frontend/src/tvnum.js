// TV channel number entry (part of the TV chunk, imported by tvnav.js). Digit keys anywhere on TV (pages, the
// full-screen player; not while typing, in a dialog, menu or picker) gather a number shown top right with the
// channel it matches; OK commits now, else it commits 1.5 s after the last digit; Back cancels. The channel
// plays like a Recent chip (goChannel: Live page route, else the mini player). Nothing loads before a digit.
import { numKey, numPush, numFind } from './tvnav-core.js';
import { D, loadData } from './data.svelte.js';
import { goChannel } from './recent.svelte.js';
import { t } from './i18n.svelte.js';

const WAIT = 1500;
const BUSY = '[aria-modal="true"], dialog[open], [role="menu"], .tvbm, .mvpick';
let buf = '';
let tm = 0;
let el = null;

function show() {
  if (!el) {
    el = document.createElement('div');
    el.className = 'tvnumpad';
    el.setAttribute('role', 'status');
    el.innerHTML = '<b></b><span></span>';
    document.body.append(el);
  }
  const c = numFind(D.channels, buf);
  el.firstChild.textContent = buf;
  el.lastChild.textContent = c ? c.name : D.loaded ? t('guide.numNone') : '…';
  el.classList.toggle('none', !c && D.loaded);
  el.hidden = false;
}

export function cancel() {
  if (!buf) return false;
  clearTimeout(tm);
  buf = '';
  if (el) el.hidden = true;
  return true;
}

function commit(n = 0) {
  if (!D.loaded && n < 30) {
    tm = setTimeout(() => commit(n + 1), 100); // channel list still on its way (pages other than Live)
    return show();
  }
  const c = numFind(D.channels, buf);
  cancel();
  if (c) goChannel(c);
}

/** Window keydown (capture), before tvnav and the players. true = the key was used. */
export function numKeydown(e, typing) {
  if (e.altKey || e.ctrlKey || e.metaKey) return false;
  const d = numKey(e.key);
  if (d) {
    if (typing || document.querySelector(BUSY)) return false;
    loadData(); // once per page load; Live has it already
    buf = numPush(buf, d);
    clearTimeout(tm);
    tm = setTimeout(commit, WAIT);
    show();
    return true;
  }
  if (!buf) return false;
  if (e.key === 'Enter') return (clearTimeout(tm), commit()), true;
  if (e.key === 'Escape' || e.key === 'Backspace') return cancel();
  return false;
}
