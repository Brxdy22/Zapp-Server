import { mount } from 'svelte';
import App from './App.svelte';
import { boot } from './profiles.svelte.js';
import { startC3 } from './c3.svelte.js'; // accent, PWA prompt, Backspace / P keys; rest lazy on idle
import { watchChunks } from './stale.js';
import { watchOutage } from './outage.svelte.js';
import { reloadData } from './data.svelte.js';
import { lazy } from './i18n.svelte.js'; // ProfilePicker strings come with its chunk

watchChunks(); // an old tab after a deploy: a lazy chunk that is gone reloads the page once
watchOutage(reloadData); // outage banner: watches fetch results only, no request while all is well

const target = document.getElementById('app');
// PIN lock: index.html already asked /api/auth/status. Locked -> lazy lock screen only (no app, no flash).
// Unknown (network error, old server) -> app as before; the server still enforces the lock.
const st = window.__zappAuth || Promise.resolve(null);

// Once in the app, a 401 marked by the server (session expired, PIN changed elsewhere) reloads to the lock screen.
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

st.then((s) => {
  if (s && s.enabled && !s.ok) return import('./Lock.svelte').then((M) => mount(M.default, { target }));
  if (s && s.enabled) watch401();
  // Profiles: "Who's watching?" (lazy chunk) when several exist and this browser has not picked one
  return boot().then((b) => {
    if (b === 'reload') return location.reload();
    if (b === 'picker') return lazy(import('./ProfilePicker.svelte'), 'profiles').then((M) => mount(M.default, { target }));
    mount(App, { target });
    startC3();
  });
});
