// TV picker for native <select>s (the Android WebView system picker looks out of place and is hard to drive
// with a remote). Own lazy chunk, plain DOM, same look as the hold-Back menu (.tvbm in tv.css). tvnav.js opens
// it from one delegated OK / mousedown listener; web keeps its native selects.
// Title (aria-label / label), option groups as headers, disabled options skipped, current value marked and
// focused. Up/Down move (wrap), OK picks: the select's value + bubbling input and change events (Svelte
// bind:value / onchange work as before). Back / Esc / Left closes unchanged. Focus goes back to the select.
import { selRows, selStep } from './tvnav-core.js';

let box = null;
export const isOpen = () => !!box?.isConnected;

const titleOf = (s) =>
  s.getAttribute('aria-label') || s.labels?.[0]?.textContent.trim() || s.title || s.closest('label')?.textContent.trim().split('\n')[0] || '';

export function open(sel) {
  if (isOpen() || !sel?.isConnected || sel.disabled) return;
  const opts = [...sel.options].map((o) => {
    const g = o.parentElement?.tagName === 'OPTGROUP' ? o.parentElement : null;
    return { label: o.label || o.textContent, value: o.value, disabled: o.disabled || !!g?.disabled, group: g ? g.label : null };
  });
  const { rows, at } = selRows(opts, sel.selectedIndex);
  if (at < 0) return; // nothing to pick
  const focus = (el) => (window.zappTV?.focus || ((x) => x.focus()))(el);
  const close = () => {
    box?.remove();
    box = null;
    if (sel.isConnected) focus(sel);
  };
  const pick = (r) => {
    const change = sel.selectedIndex !== r.o;
    close();
    if (!change) return;
    sel.selectedIndex = r.o;
    sel.dispatchEvent(new Event('input', { bubbles: true }));
    sel.dispatchEvent(new Event('change', { bubbles: true }));
  };
  box = document.createElement('div');
  box.className = 'tvbm tvsm';
  const d = document.createElement('div');
  d.setAttribute('role', 'dialog');
  d.setAttribute('aria-modal', 'true');
  const title = titleOf(sel);
  if (title) {
    const q = document.createElement('p');
    q.id = 'tvsm-q';
    q.textContent = title;
    d.setAttribute('aria-labelledby', q.id);
    d.append(q);
  }
  const list = document.createElement('div');
  list.className = 'tvsm-l';
  list.setAttribute('role', 'listbox');
  const els = rows.map((r) => {
    if (r.o == null) {
      const h = document.createElement('div');
      h.className = 'tvsm-g';
      h.setAttribute('role', 'presentation');
      h.textContent = r.g;
      return list.appendChild(h);
    }
    const b = document.createElement('button');
    b.type = 'button';
    b.setAttribute('role', 'option');
    b.setAttribute('aria-selected', r.on ? 'true' : 'false');
    if (r.on) b.className = 'on';
    b.textContent = r.label;
    if (r.disabled) b.disabled = true;
    else b.onclick = () => pick(r);
    return list.appendChild(b);
  });
  d.append(list);
  let i = at;
  d.addEventListener('keydown', (e) => {
    e.stopPropagation(); // rows, players and the D-pad nav never see these keys
    const k = e.key;
    if (k === 'Escape' || k === 'ArrowLeft' || k === 'GoBack' || k === 'BrowserBack') {
      e.preventDefault();
      return close();
    }
    if (k === 'Enter' && e.repeat) return e.preventDefault();
    if (k === 'ArrowUp' || k === 'ArrowDown') {
      e.preventDefault();
      const cur = els.indexOf(document.activeElement);
      const j = selStep(rows, cur < 0 ? i : cur, k === 'ArrowUp' ? -1 : 1);
      if (j >= 0) focus(els[(i = j)]);
    } else if (k === 'ArrowRight' || k === 'Tab' || k === 'PageUp' || k === 'PageDown') e.preventDefault();
  });
  box.addEventListener('pointerdown', (e) => e.target === box && close());
  box.append(d);
  (document.fullscreenElement || document.body).append(box);
  focus(els[at]);
}
