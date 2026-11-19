// Loaded once the browser is idle after the first paint (c3.svelte.js): UI text for the main bundle,
// service worker (production builds only), live Media Session, reminder timer.
import { t } from './i18n.svelte.js';
import { P, togglePlay, tryPlay, liveState, seekLive } from './player.svelte.js';
import { S } from './settings.svelte.js';
import { MS, msOk, setHandlers, setMeta, setState, abs } from './media.svelte.js';
import { goChannel, lastChannel } from './recent.svelte.js';
import { RM, startReminders } from './reminders.svelte.js';
import { pid } from './profiles.svelte.js';

export function start(L) {
  L.t = t;
  if (import.meta.env.PROD && 'serviceWorker' in navigator && isSecureContext) {
    // a tab left open checks for a new build when it comes back (at most every 10 min): the new worker
    // takes over at once (skipWaiting + clients.claim), old caches go
    navigator.serviceWorker.register('/sw.js').then((reg) => {
      let at = Date.now();
      document.addEventListener('visibilitychange', () => {
        if (document.visibilityState !== 'visible' || Date.now() - at < 600000) return;
        at = Date.now();
        reg.update().catch(() => {});
      });
    }, () => {});
    // notification click (sw.js) on an open window: go to the channel
    navigator.serviceWorker.addEventListener('message', (e) => {
      const h = e.data?.zapp === 'open' && e.data.hash;
      if (typeof h === 'string' && h.startsWith('#/')) location.hash = h;
    });
  }
  if (RM.list.length || pid === 1) startReminders(); // Default profile: the server list may have some (dev65)
  if (msOk) liveSession();
}

const skip = (s) => {
  const st = liveState();
  if (st) seekLive(st.cur + s);
};

const live = {
  play: () => tryPlay(),
  pause: () => !P.paused && togglePlay(),
  seekbackward: (d) => skip(-(d?.seekOffset || S.skipStep)),
  seekforward: (d) => skip(d?.seekOffset || S.skipStep),
  seekto: (d) => d && Number.isFinite(d.seekTime) && seekLive(d.seekTime),
  previoustrack: () => goChannel(lastChannel()),
};

// Live session: follows the playing channel and its play state; steps aside while a VOD player owns it.
function liveSession() {
  let shown = null;
  $effect.root(() => {
    $effect(() => {
      const ch = P.ch;
      const paused = P.paused;
      if (MS.vod > 0) return void (shown = null);
      if (!ch) {
        if (shown) (setMeta(null), setHandlers({}), setState('none'));
        shown = null;
        return;
      }
      if (shown !== ch.id) {
        shown = ch.id;
        const art = ch.logo_id ? abs(`/api/logo/${ch.logo_id}`) : abs('/icons/icon-512.png');
        setMeta({ title: ch.name, artist: ch.number != null ? `${ch.number} · Zapp` : 'Zapp', artwork: [{ src: art }] });
        setHandlers(live);
      }
      setState(paused ? 'paused' : 'playing');
    });
  });
}
