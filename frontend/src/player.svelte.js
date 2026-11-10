// App-wide player store. Up to 4 tiles, each with its own <video> and
// hls.js instance. Elements live in Player.svelte and are never remounted.
// One ACTIVE tile has sound and the saved volume; others are muted.
// P.ch / P.paused mirror the active tile for the rest of the app.
import Hls from 'hls.js';

export const MAX_TILES = 4; // cap (no Settings page yet)
const N = 4;

export const P = $state({
  ch: null, // active tile's channel
  paused: true, // active tile paused
  active: 0,
  layout: 1, // 1, 2 or 4 tiles
  floating: false, // user popped out while on the Live page
  dockEl: null, // Live page dock target (null on other routes)
  handled: null, // last routed channel id acted on
  muted: false,
  volume: 0.5,
  dockH: null, // docked preview height px; null = page default
});

// Per-tile reactive state
export const T = $state(Array.from({ length: N }, () => ({ ch: null, error: '', blocked: false })));

// Per-tile runtime (not reactive)
const R = Array.from({ length: N }, () => ({
  video: null,
  hls: null,
  token: 0,
  attempts: 0,
  tries: 0,
  wasPaused: false,
}));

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
P.dockH = load('zapp.dockH', null);
P.layout = [1, 2, 4].includes(load('zapp.layout', 1)) ? Math.min(load('zapp.layout', 1), MAX_TILES) : 1;

// Saved channel ids of all tiles + active index (restored by the Live page)
export const savedTiles = load('zapp.tiles', { ids: [], active: 0 });
if (savedTiles.active >= 0 && savedTiles.active < P.layout) P.active = savedTiles.active;

function persistTiles() {
  save('zapp.tiles', { ids: T.map((t) => t.ch?.id ?? null), active: P.active });
}

function sync() {
  P.ch = T[P.active].ch;
  const v = R[P.active].video;
  P.paused = v ? v.paused : true;
}

function applyAudio(i) {
  const v = R[i].video;
  if (!v) return;
  if (i === P.active) {
    v.volume = P.volume;
    v.muted = P.muted;
  } else v.muted = true;
}

export function attach(i, el) {
  const r = R[i];
  r.video = el;
  applyAudio(i);
  el.addEventListener('volumechange', () => {
    if (i !== P.active) return;
    P.volume = el.volume;
    P.muted = el.muted;
    save('zapp.volume', { volume: el.volume, muted: el.muted });
  });
  el.addEventListener('pause', () => {
    r.wasPaused = true;
    if (i === P.active) P.paused = true;
  });
  el.addEventListener('play', () => {
    if (i === P.active) P.paused = false;
    T[i].blocked = false;
    resume(i);
  });
}

// Autoplay with a per-start token so stale retries are ignored. AbortError
// (load swap / element move) is normal: retry shortly. The play overlay shows
// only when autoplay is refused with no user activation yet, or after retries.
function unblockOnClick() {
  const go = () => {
    removeEventListener('pointerdown', go, true);
    removeEventListener('keydown', go, true);
    T.forEach((t, i) => t.blocked && tryPlay(i));
  };
  addEventListener('pointerdown', go, true);
  addEventListener('keydown', go, true);
}

export function tryPlay(i = P.active, my = R[i].token) {
  const r = R[i];
  if (!r.video || my !== r.token) return;
  r.video.play().then(
    () => my === r.token && (T[i].blocked = false),
    (e) => {
      if (my !== r.token || !T[i].ch) return;
      const active = navigator.userActivation ? navigator.userActivation.hasBeenActive : true;
      if (e?.name === 'NotAllowedError' && !active) {
        T[i].blocked = true;
        return unblockOnClick();
      }
      if (r.attempts++ < 4) return setTimeout(() => tryPlay(i, my), 400);
      if (e?.name === 'NotAllowedError') {
        T[i].blocked = true;
        unblockOnClick();
      }
    }
  );
}

function stopHls(i) {
  const r = R[i];
  r.token++;
  if (r.hls) r.hls.destroy();
  r.hls = null;
  if (r.video) {
    r.video.removeAttribute('src');
    r.video.load();
  }
}

// Start channel ch in tile i (rebuild = retry after error, keeps try count)
export function playIn(i, ch, rebuild = false) {
  const r = R[i];
  const video = r.video;
  if (!video) return;
  T[i].ch = ch;
  T[i].blocked = false;
  T[i].error = '';
  if (!rebuild) r.tries = 0;
  if (r.hls) r.hls.destroy();
  r.hls = null;
  r.wasPaused = false;
  const my = ++r.token;
  r.attempts = 0;
  const src = `/api/live/${ch.id}/index.m3u8`;
  applyAudio(i);
  if (Hls.isSupported()) {
    const small = i !== P.active;
    const h = (r.hls = new Hls({
      // Upstream TS arrives in bursts with gaps up to ~8 s, so sit ~12 s
      // behind the newest segment to ride them out; past 20 s jump back.
      liveSyncDuration: 12,
      liveMaxLatencyDuration: 20,
      maxLiveSyncPlaybackRate: 1, // no speed-up catch-up (it drained the buffer)
      lowLatencyMode: false,
      maxBufferLength: 30,
      ...(small ? { maxBufferLength: 20 } : {}),
    }));
    h.on(Hls.Events.FRAG_BUFFERED, () => (r.tries = 0));
    h.on(Hls.Events.ERROR, (_, d) => {
      console.warn('hls', `tile ${i + 1}`, d.type, d.details, d.response?.code ?? '', d.fatal ? 'fatal' : '');
      if (!d.fatal || h !== r.hls) return;
      if (r.tries++ >= 5) {
        h.destroy();
        r.hls = null;
        const code = d.response?.code ? ` (HTTP ${d.response.code})` : '';
        T[i].error = `${d.type}: ${d.details}${code}`;
        return;
      }
      if (d.type === Hls.ErrorTypes.MEDIA_ERROR) return h.recoverMediaError();
      // Network/manifest/level errors (e.g. stale playlist after a server
      // restart): rebuild from scratch with a growing delay.
      setTimeout(() => h === r.hls && T[i].ch === ch && playIn(i, ch, true), 1000 * r.tries);
    });
    h.on(Hls.Events.MANIFEST_PARSED, () => tryPlay(i, my));
    h.loadSource(src);
    h.attachMedia(video);
  } else {
    video.src = src;
  }
  video.addEventListener('canplay', () => video.paused && tryPlay(i, my), { once: true });
  applyAudio(i);
  tryPlay(i, my);
  if (i === P.active) sync();
  persistTiles();
}

// Load a channel into the active tile
export function play(ch) {
  playIn(P.active, ch);
}

// Resume after pause: reload and jump to live edge if the window moved past us.
function resume(i) {
  const r = R[i];
  if (!r.hls || !r.wasPaused) return;
  r.wasPaused = false;
  r.hls.startLoad(-1);
  const edge = r.hls.liveSyncPosition;
  const v = r.video;
  const start = v.seekable.length ? v.seekable.start(0) : 0;
  if (edge != null && v.currentTime < start) v.currentTime = edge;
}

export function retry(i = P.active) {
  if (T[i].ch) playIn(i, T[i].ch);
}

function setHash() {
  const h = P.ch ? `#/live/${P.ch.id}` : '#/live';
  if (!P.dockEl || location.hash === h) return;
  P.handled = P.ch?.id ?? null;
  history.replaceState(null, '', h);
  dispatchEvent(new HashChangeEvent('hashchange'));
}

export function setActive(i) {
  if (i === P.active || i < 0 || i >= P.layout) return;
  const prev = P.active;
  P.active = i;
  applyAudio(prev);
  applyAudio(i);
  sync();
  persistTiles();
  setHash();
}

export function closeTile(i = P.active) {
  stopHls(i);
  T[i].ch = null;
  T[i].error = '';
  T[i].blocked = false;
  if (i === P.active) {
    for (let k = 1; k < P.layout; k++) {
      const j = (i + k) % P.layout;
      if (T[j].ch) {
        P.active = j;
        applyAudio(j);
        if (!R[j].hls) playIn(j, T[j].ch); // was suspended (mini player)
        break;
      }
    }
    sync();
    setHash();
  }
  persistTiles();
  if (!P.ch) P.floating = false;
}

// Mini player close = close the active tile
export const close = () => closeTile(P.active);

export function setLayout(n) {
  if (![1, 2, 4].includes(n) || n > MAX_TILES) return;
  P.layout = n;
  save('zapp.layout', n);
  if (P.active >= n) {
    // keep the playing channel: move it into tile 0
    const ch = T[P.active].ch;
    stopHls(P.active);
    T[P.active].ch = null;
    P.active = 0;
    if (ch && T[0].ch?.id !== ch.id) playIn(0, ch);
    applyAudio(0);
  }
  for (let i = n; i < N; i++) {
    stopHls(i);
    T[i].ch = null;
  }
  sync();
  persistTiles();
}

// Non-active tiles run only while docked on the Live page
export function suspendOthers() {
  for (let i = 0; i < N; i++) if (i !== P.active && R[i].hls) stopHls(i);
}
export function resumeOthers() {
  for (let i = 0; i < P.layout; i++) if (i !== P.active && T[i].ch && !R[i].hls) playIn(i, T[i].ch);
}

export function togglePlay() {
  const v = R[P.active].video;
  if (!v) return;
  if (v.paused) tryPlay(P.active);
  else v.pause();
}
export function setMuted(m) {
  const v = R[P.active].video;
  if (v) v.muted = m;
}
export function setVolume(x) {
  const v = R[P.active].video;
  if (!v) return;
  v.volume = x;
  if (x > 0 && v.muted) v.muted = false;
}

// Live page dock target. On destroy, move the player out synchronously so the
// <video> elements are back in the document before the browser would pause them.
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
