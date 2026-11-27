// Title page trailer (0.6-dev82): pure parts, no DOM. The page shows the title's YouTube trailer in a
// youtube-nocookie iframe behind the hero shade (Trailer.svelte, lazy chunk). Raw postMessage, no iframe_api
// script. Volume: the saved player level (zapp.volume, never full) on the web, 100 on TV (the TV sets it).

import { okId } from './trgate.js';

export { okId };
export const YT = 'https://www.youtube-nocookie.com';

export function embedUrl(id, origin, muted) {
  const q = new URLSearchParams({
    autoplay: '1', mute: muted ? '1' : '0', controls: '0', disablekb: '1', fs: '0', rel: '0', iv_load_policy: '3',
    playsinline: '1', cc_load_policy: '0', modestbranding: '1', loop: '1', playlist: id, enablejsapi: '1', origin,
  });
  return `${YT}/embed/${id}?${q}`;
}

/** Start sound: web = saved level (0-100) and mute from zapp.volume, TV = 100 unmuted. saved = parsed zapp.volume */
export function level(tv, saved) {
  if (tv) return { vol: 100, muted: false };
  const v = saved && typeof saved.volume === 'number' && isFinite(saved.volume) ? Math.min(1, Math.max(0, saved.volume)) : 0.5;
  const vol = Math.round(v * 100);
  return { vol: vol || 1, muted: !!saved?.muted || vol === 0 };
}

/** YouTube widget message -> { ev: 'ready' | 'state' | 'error', v } or null (anything else / junk) */
export function parse(data) {
  let m = data;
  if (typeof m === 'string') {
    if (m.length > 20000 || m[0] !== '{') return null;
    try {
      m = JSON.parse(m);
    } catch {
      return null;
    }
  }
  if (!m || typeof m !== 'object') return null;
  if (m.event === 'onReady') return { ev: 'ready' };
  if (m.event === 'onStateChange' && typeof m.info === 'number') return { ev: 'state', v: m.info };
  if (m.event === 'onError') return { ev: 'error', v: m.info };
  if (m.event === 'infoDelivery' && m.info && typeof m.info.playerState === 'number') return { ev: 'state', v: m.info.playerState };
  return null;
}
export const cmd = (func, args = []) => JSON.stringify({ event: 'command', func, args, id: 1, channel: 'widget' });
export const LISTEN = JSON.stringify({ event: 'listening', id: 1, channel: 'widget' });

// Player states: -1 unstarted, 0 ended, 1 playing, 2 paused, 3 buffering, 5 cued
export const PLAYING = 1;
/** Sound blocked by the browser -> go muted + play, show Unmute. st: { muted (asked muted), ours (we paused it),
 *  played (reached playing with sound), state (last), ready, waited (ms since ready) }. Paused by the browser at
 *  once, or still not playing SOUND_WAIT after ready (unstarted / cued; buffering waits). */
export const SOUND_WAIT = 2500;
export function blocked(st) {
  if (!st || st.muted || st.ours || st.played) return false;
  return st.state === 2 || (!!st.ready && st.waited >= SOUND_WAIT && st.state !== PLAYING && st.state !== 3);
}
