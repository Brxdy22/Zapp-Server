// Media Session (OS media keys, lock screen, headset buttons): title, artwork, play/pause, seek.
// Live: one effect in c3-idle.svelte.js follows the playing channel. VOD: the `vodMedia` action on the movie
// <video> takes over while it is mounted, then hands back to live.
import { S } from './settings.svelte.js';
import { setPipVideo } from './pip.svelte.js';

const M = typeof navigator !== 'undefined' ? navigator.mediaSession : null;
export const msOk = !!M && typeof MediaMetadata !== 'undefined';
const ACTIONS = ['play', 'pause', 'stop', 'seekbackward', 'seekforward', 'seekto', 'previoustrack', 'nexttrack'];

export const MS = $state({ vod: 0 }); // > 0 while a VOD player owns the session

export function setHandlers(h) {
  if (!msOk) return;
  for (const a of ACTIONS) {
    try {
      M.setActionHandler(a, h[a] || null);
    } catch {} // action not supported by this browser
  }
}

export function setMeta(m) {
  if (!msOk) return;
  try {
    M.metadata = m ? new MediaMetadata(m) : null;
  } catch {}
}

export function setState(s) {
  if (msOk) M.playbackState = s;
}

export const abs = (u) => new URL(u, location.href).href;

/** Svelte action for the VOD <video>: use:vodMedia={title}. */
export function vodMedia(node, title) {
  setPipVideo(node);
  if (!msOk) return { destroy: () => setPipVideo(null) };
  MS.vod++;
  const meta = (t) => setMeta({ title: t || 'Zapp', artist: 'Zapp', artwork: [{ src: abs('/icons/icon-512.png'), sizes: '512x512', type: 'image/png' }] });
  const pos = () => {
    const d = node.duration;
    if (!isFinite(d) || d <= 0) return;
    try {
      M.setPositionState({ duration: d, position: Math.min(d, Math.max(0, node.currentTime)), playbackRate: node.playbackRate || 1 });
    } catch {}
  };
  const to = (t) => {
    const d = isFinite(node.duration) ? node.duration : Infinity;
    node.currentTime = Math.max(0, Math.min(d - 1, t));
    pos();
  };
  const st = () => (setState(node.paused ? 'paused' : 'playing'), pos());
  meta(title);
  setHandlers({
    play: () => node.play().catch(() => {}),
    pause: () => node.pause(),
    seekbackward: (d) => to(node.currentTime - (d?.seekOffset || S.skipStep)),
    seekforward: (d) => to(node.currentTime + (d?.seekOffset || S.skipStep)),
    seekto: (d) => d && Number.isFinite(d.seekTime) && to(d.seekTime),
  });
  const ev = ['play', 'pause', 'durationchange', 'seeked', 'ratechange'];
  ev.forEach((n) => node.addEventListener(n, st));
  return {
    update: meta,
    destroy() {
      ev.forEach((n) => node.removeEventListener(n, st));
      setPipVideo(null);
      setMeta(null);
      setHandlers({});
      setState('none');
      MS.vod--; // live effect (c3-idle.svelte.js) takes the session back if a channel plays
    },
  };
}
