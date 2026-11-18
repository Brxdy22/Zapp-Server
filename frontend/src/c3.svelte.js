// Small always-loaded glue for: accent colour, PWA install prompt, the last-channel (Backspace) and
// picture-in-picture (P) keys, and lazy UI text. Everything heavier (service worker, i18n, media
// session, reminder timer) is in c3-idle.svelte.js, loaded once the browser is idle after the first paint.
import './accent.css';
import { S } from './settings.svelte.js';
import { P, activeVideo } from './player.svelte.js';
import { goChannel, lastChannel } from './recent.svelte.js';
import { togglePip, pipVideo } from './pip.svelte.js';
import { setFavicon } from './favicon.js';

// UI text for main-bundle components: i18n (English catalogue) arrives with the idle chunk; until then ''.
export const L = $state({ t: null });
export const lt = (k, v) => (L.t ? L.t(k, v) : '');

// PWA: keep the browser's install prompt for the Settings button (Chrome / Edge / Android)
export const PWA = $state({ prompt: null, installed: false });
try {
  PWA.installed = matchMedia('(display-mode: standalone)').matches || navigator.standalone === true;
} catch {}
addEventListener('beforeinstallprompt', (e) => {
  e.preventDefault();
  PWA.prompt = e;
});
addEventListener('appinstalled', () => {
  PWA.prompt = null;
  PWA.installed = true;
});

// Accent: a data attribute on <html>, colours in accent.css (theme-aware). Set now (cached setting) and on change.
const root = document.documentElement;
const setAccent = (a) => (a ? (root.dataset.accent = a) : delete root.dataset.accent);
setAccent(S.accent);
// Theme: html.light (set before paint by index.html from the cached setting), dark otherwise. One class flip,
// no transition: every colour is a token in App.svelte / accent.css.
const meta = document.querySelector('meta[name=theme-color]');
const setTheme = (th) => {
  const l = th === 'light';
  root.classList.toggle('light', l);
  meta?.setAttribute('content', l ? '#f4f5f7' : '#0f1114');
};
setTheme(S.theme);
// Tab favicon follows the logo colour (accent + theme), favicon.js: a data URI, no request
setFavicon(S.accent, S.theme === 'light');
$effect.root(() => {
  $effect(() => setAccent(S.accent));
  $effect(() => setTheme(S.theme));
  $effect(() => setFavicon(S.accent, S.theme === 'light'));
});

// Backspace: last channel. P: picture in picture (VOD player if open, else the live tile). Not while typing.
addEventListener('keydown', (e) => {
  if (e.defaultPrevented || e.ctrlKey || e.metaKey || e.altKey) return;
  const t = e.target;
  if (t.isContentEditable || t.closest?.('input, textarea, select, [role="dialog"]')) return;
  if (e.key === 'Backspace' && !e.shiftKey) {
    // only where live TV is in use: a channel is playing, or the Live page is open
    const c = P.ch || location.hash.startsWith('#/live') ? lastChannel() : null;
    if (!c) return;
    e.preventDefault();
    goChannel(c);
  } else if (e.key === 'p' && !e.shiftKey) {
    const v = pipVideo() || (P.ch ? activeVideo() : null);
    if (!v) return;
    e.preventDefault();
    togglePip(v);
  }
});

let started = false;
/** After the app is mounted: load the idle chunk (never before the first paint). */
export function startC3() {
  if (started) return;
  started = true;
  const go = () => import('./c3-idle.svelte.js').then((m) => m.start(L)).catch(() => {});
  if ('requestIdleCallback' in window) requestIdleCallback(go, { timeout: 3000 });
  else setTimeout(go, 1200);
}

