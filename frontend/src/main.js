import { mount } from 'svelte';
import App from './App.svelte';
import { boot } from './profiles.svelte.js';
import { startC3 } from './c3.svelte.js'; // accent, PWA prompt, Backspace / P keys; rest lazy on idle
import { watchChunks } from './stale.js';
import { watchOutage } from './outage.svelte.js';
import { reloadData } from './data.svelte.js';
import { lazy } from './i18n.svelte.js'; // ProfilePicker strings come with its chunk
import { setWho, who } from './session.js';
import { startTvCfg } from './tvcfg.js'; // 1.1.4-dev1: server-pushed TV config (device token only)
import { startAwake } from './tvawake.js'; // dev93: TV app only (ZappApp.awake); web: returns at once
import { startText } from './webtext.js'; // dev110: web text size (profile pref), before the first mount

watchChunks(); // an old tab after a deploy: a lazy chunk that is gone reloads the page once
watchOutage(reloadData); // outage banner: watches fetch results only, no request while all is well

const target = document.getElementById('app');
// Dispatcharr login: index.html already asked /api/auth/status. Signed out -> lazy sign-in page only (no app,
// no flash). Unknown (network error, old server) -> app as before; the server still enforces the login.
const st = window.__zappAuth || Promise.resolve(null);
// TV mode (index.html set html.tv): D-pad nav, 10-foot CSS, Back key. Own lazy chunk, loaded before the first
// mount (sign-in and profile picker too); a desktop never downloads it.
const tv = document.documentElement.classList.contains('tv') && import('./tvnav.js').catch(() => {});

// Once in the app, a 401 marked by the server (session expired or signed out elsewhere) reloads to the sign-in page.
function watch401() {
  const f0 = window.fetch;
  let gone = false;
  window.fetch = (...a) =>
    f0(...a).then((r) => {
      if (r.status === 401 && !gone && r.headers.get('x-zapp-locked')) {
        gone = true;
        location.reload();
      }
      return r;
    });
}

Promise.all([st, tv]).then(([s]) => {
  if (s && s.enabled && !s.ok) return lazy(import('./Login.svelte'), 'login').then((M) => mount(M.default, { target }));
  setWho(s);
  startTvCfg(who.device);
  if (s && s.enabled) watch401();
  // Profiles: "Who's watching?" (lazy chunk) when several exist and this browser has not picked one
  return boot().then((b) => {
    if (b === 'reload') return location.reload();
    if (b === 'picker') return lazy(import('./ProfilePicker.svelte'), 'profiles').then((M) => mount(M.default, { target }));
    if (!document.documentElement.classList.contains('tv')) startText();
    mount(App, { target });
    startC3();
    startAwake();
  });
});
