// Hold-Back menu (TV, APK: a held Back key calls zappTV.backHold()): "What do you want to do?" with Exit Zapp,
// Reload, Go to Dashboard, Cancel. Own lazy chunk, plain DOM (no component), loaded on the first hold.
// Up/Down move (wrap), OK picks, Back / Esc / Left closes and gives focus back. Its keys stop here.
import { t } from './i18n.svelte.js';

let box = null;
export const isOpen = () => !!box?.isConnected;

/** items: tvnav-core backItems() keys */
export function open(items) {
  if (isOpen()) return;
  const prev = document.activeElement;
  const app = window.ZappApp;
  const run = {
    exit: () => app.exit(),
    tvapp: () => app.settings(),
    reload: () => (app?.reload ? app.reload() : location.reload()),
    dash: () => (location.hash = '#/dashboard'),
    cancel: () => {},
  };
  const focus = (el) => (window.zappTV?.focus || ((x) => x.focus()))(el);
  const close = (back = true) => {
    box?.remove();
    box = null;
    if (back && prev?.isConnected && prev !== document.body) focus(prev);
  };
  box = document.createElement('div');
  box.className = 'tvbm';
  const d = document.createElement('div');
  d.setAttribute('role', 'dialog');
  d.setAttribute('aria-modal', 'true');
  d.setAttribute('aria-labelledby', 'tvbm-q');
  const q = document.createElement('p');
  q.id = 'tvbm-q';
  q.textContent = t('tvback.ask');
  d.append(q);
  const btns = items.map((k) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.textContent = t(`tvback.${k}`);
    b.onclick = () => {
      close(k === 'cancel');
      run[k]();
    };
    d.append(b);
    return b;
  });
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
      const i = btns.indexOf(document.activeElement);
      focus(btns[(i + (k === 'ArrowUp' ? -1 : 1) + btns.length) % btns.length]);
    } else if (k === 'ArrowRight' || k === 'Tab') e.preventDefault();
  });
  box.addEventListener('pointerdown', (e) => e.target === box && close());
  box.append(d);
  document.body.append(box);
  focus(btns[0]);
}
