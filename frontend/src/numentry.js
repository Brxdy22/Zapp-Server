// Channel number entry state machine (dev110: shared by the TV, tvnum.js, and the web Live page, Guide.svelte).
// Digits gather (shown with the channel they match); OK commits now, else WAIT ms after the last digit; Back /
// Escape / Backspace cancels. Pure apart from the injected parts (numentry.test.js drives it with fake timers):
//   list()      channels to search (D.channels)        ready()  list loaded (false: commit waits, up to 3 s)
//   go(c)       play the channel                       show(buf, c, ready) / hide()  the pad
//   busy()      a dialog / menu is open: digits pass   load()   start loading the list (optional)
//   timers      { set(fn, ms), clear(id) } (default: setTimeout / clearTimeout)
import { numKey, numPush, numFind } from './chnum.js';

export const WAIT = 1500;

export function numEntry({ list, ready = () => true, go, show, hide, busy = () => false, load = null, timers = null, wait = WAIT }) {
  const set = timers?.set || ((f, ms) => setTimeout(f, ms));
  const clear = timers?.clear || ((id) => clearTimeout(id));
  let buf = '';
  let tm = 0;
  const paint = () => show(buf, numFind(list(), buf), ready());

  function cancel() {
    if (!buf) return false;
    clear(tm);
    buf = '';
    hide();
    return true;
  }
  function commit(n = 0) {
    if (!ready() && n < 30) {
      tm = set(() => commit(n + 1), 100); // channel list still on its way
      return paint();
    }
    const c = numFind(list(), buf);
    cancel();
    if (c) go(c);
  }
  /** keydown (capture, before other handlers). typing: focus in a text field. true = the key was used. */
  function keydown(e, typing = false) {
    if (e.altKey || e.ctrlKey || e.metaKey) return false;
    const d = numKey(e.key);
    if (d) {
      if (typing || busy()) return false;
      load?.();
      buf = numPush(buf, d);
      clear(tm);
      tm = set(commit, wait);
      paint();
      return true;
    }
    if (!buf) return false;
    if (e.key === 'Enter') return clear(tm), commit(), true;
    if (e.key === 'Escape' || e.key === 'Backspace') return cancel();
    return false;
  }
  return { keydown, cancel, get buf() {
    return buf;
  } };
}

/** A fixed pad element (created on first use): class cls, <b> digits + <span> channel name. */
export function numPad(cls, noneText, waitText = '…') {
  let el = null;
  return {
    show(buf, c, ready) {
      if (!el) {
        el = document.createElement('div');
        el.className = cls;
        el.setAttribute('role', 'status');
        el.innerHTML = '<b></b><span></span>';
        document.body.append(el);
      }
      el.firstChild.textContent = buf;
      el.lastChild.textContent = c ? c.name : ready ? noneText() : waitText;
      el.classList.toggle('none', !c && ready);
      el.hidden = false;
    },
    hide() {
      if (el) el.hidden = true;
    },
  };
}
