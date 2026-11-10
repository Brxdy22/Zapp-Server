// One app-wide player: one <video>, one hls.js instance, never remounted.
import Hls from 'hls.js';

export const P = $state({
  ch: null, // playing channel
  floating: false, // user popped out while on Live
  dockEl: null, // Live page dock target (null when not on Live)
  handled: null, // last routed channel id acted on
  blocked: false, // autoplay refused: show play overlay
  error: '', // fatal playback error after retries
  paused: true,
  muted: false,
  volume: 0.5,
});

let video = null;
let hls = null;
let wasPaused = false;
let tries = 0; // fatal-error retries for the current channel, kept across rebuilds

function load(key, dflt) {
  try {
    const v = localStorage.getItem(key);
    return v == null ? dflt : JSON.parse(v);
  } catch {
    return dflt;
  }
}
export function save(key, v) {
  try {
    localStorage.setItem(key, JSON.stringify(v));
  } catch {}
}

const vol = load('zapp.volume', { volume: 0.5, muted: false });
P.volume = typeof vol.volume === 'number' ? Math.min(1, Math.max(0, vol.volume)) : 0.5;
P.muted = !!vol.muted;

function applyVolume() {
  if (!video) return;
  video.volume = P.volume;
  video.muted = P.muted;
}

export function attach(el) {
  video = el;
  applyVolume();
  el.addEventListener('volumechange', () => {
    P.volume = el.volume;
    P.muted = el.muted;
    save('zapp.volume', { volume: el.volume, muted: el.muted });
  });
  el.addEventListener('pause', () => {
    wasPaused = true;
    P.paused = true;
  });
  el.addEventListener('play', () => {
    P.paused = false;
    P.blocked = false;
    resume();
  });
}

// Autoplay. Each channel start gets a token so stale retries are ignored.
// AbortError (load swap / element move) is normal: retry shortly. The play
// overlay shows only when the browser refuses autoplay with no user
// activation yet (e.g. page opened on a bookmarked channel), or after retries.
let token = 0;
let attempts = 0;

function unblockOnClick() {
  const go = () => {
    removeEventListener('pointerdown', go, true);
    removeEventListener('keydown', go, true);
    if (P.blocked) tryPlay();
  };
  addEventListener('pointerdown', go, true);
  addEventListener('keydown', go, true);
}

export function tryPlay(my = token) {
  if (!video || my !== token) return;
  video.play().then(
    () => my === token && (P.blocked = false),
    (e) => {
      if (my !== token || !P.ch) return;
      const active = navigator.userActivation ? navigator.userActivation.hasBeenActive : true;
      if (e?.name === 'NotAllowedError' && !active) {
        P.blocked = true;
        return unblockOnClick();
      }
      if (attempts++ < 4) return setTimeout(() => tryPlay(my), 400);
      if (e?.name === 'NotAllowedError') {
        P.blocked = true;
        unblockOnClick();
      }
    }
  );
}

export function play(ch, rebuild = false) {
  if (!video) return;
  P.ch = ch;
  P.blocked = false;
  P.error = '';
  if (!rebuild) tries = 0;
  const src = `/api/live/${ch.id}/index.m3u8`;
  if (hls) hls.destroy();
  hls = null;
  wasPaused = false;
  const my = ++token;
  attempts = 0;
  applyVolume();
  if (Hls.isSupported()) {
    const h = (hls = new Hls({ liveSyncDurationCount: 3 }));
    h.on(Hls.Events.FRAG_BUFFERED, () => (tries = 0));
    h.on(Hls.Events.ERROR, (_, d) => {
      console.warn('hls', d.type, d.details, d.response?.code ?? '', d.fatal ? 'fatal' : '');
      if (!d.fatal || h !== hls) return;
      if (tries++ >= 5) {
        h.destroy();
        if (h === hls) hls = null;
        const code = d.response?.code ? ` (HTTP ${d.response.code})` : '';
        P.error = `${d.type}: ${d.details}${code}`;
        return;
      }
      if (d.type === Hls.ErrorTypes.MEDIA_ERROR) return h.recoverMediaError();
      // Network/manifest/level errors (e.g. stale playlist after a server
      // restart): rebuild from scratch with a growing delay.
      const ch = P.ch;
      setTimeout(() => h === hls && P.ch === ch && play(ch, true), 1000 * tries);
    });
    h.on(Hls.Events.MANIFEST_PARSED, () => tryPlay(my));
    h.loadSource(src);
    h.attachMedia(video);
  } else {
    video.src = src;
  }
  video.addEventListener('canplay', () => video.paused && tryPlay(my), { once: true });
  applyVolume();
  tryPlay(my);
}

// Resume after pause: reload and jump to live edge if the window moved past us.
function resume() {
  if (!hls || !wasPaused) return;
  wasPaused = false;
  hls.startLoad(-1);
  const edge = hls.liveSyncPosition;
  const start = video.seekable.length ? video.seekable.start(0) : 0;
  if (edge != null && video.currentTime < start) video.currentTime = edge;
}

export function retry() {
  if (P.ch) play(P.ch);
}

export function togglePlay() {
  if (!video) return;
  if (video.paused) tryPlay();
  else video.pause();
}

export function setMuted(m) {
  if (video) video.muted = m;
}
export function setVolume(v) {
  if (!video) return;
  video.volume = v;
  if (v > 0 && video.muted) video.muted = false;
}

export function close() {
  if (hls) hls.destroy();
  hls = null;
  if (video) {
    video.removeAttribute('src');
    video.load();
  }
  P.ch = null;
  P.floating = false;
  P.blocked = false;
  P.error = '';
}

// Live page dock target. On destroy, move the player out synchronously so the
// <video> is back in the document before the browser would pause it.
export const host = { box: null, layer: null };
export function dockTarget(node) {
  P.dockEl = node;
  return {
    destroy() {
      if (host.box && host.layer && node.contains(host.box)) host.layer.appendChild(host.box);
      if (P.dockEl === node) P.dockEl = null;
    },
  };
}

// Docked preview height (px), shared by Live and Guide; null = page default.
P.dockH = load('zapp.dockH', null);
export function dockLimits() {
  return { min: 160, max: Math.max(160, Math.round(innerHeight * 0.6)) };
}
export function setDockH(h, persist = true) {
  if (h == null) P.dockH = null;
  else {
    const { min, max } = dockLimits();
    P.dockH = Math.round(Math.min(max, Math.max(min, h)));
  }
  if (persist) save('zapp.dockH', P.dockH);
}
