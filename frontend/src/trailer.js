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
  if (!st || st.muted || st.ours || st.user || st.played) return false;
  return st.state === 2 || (!!st.ready && st.waited >= SOUND_WAIT && st.state !== PLAYING && st.state !== 3);
}

// Pause (dev87): st.user = the user paused it. Back in view resumes only what we paused (out of view), never a
// user pause; Play by the user clears both.
export const autoResume = (st) => !!(st && st.ours && !st.user);

// Details auto-hide (dev87): while the trailer plays, the hero text fades after IDLE_MS without activity (mouse,
// touch, key / D-pad, focus, scroll); the buttons row stays. One clock per playing trailer, activity throttled.
export const IDLE_MS = 4000;
// dev94: the first fade comes FIRST_MS after the video really plays (not a full IDLE_MS); later ones IDLE_MS
export const FIRST_MS = 1800;
export const THROTTLE_MS = 200;
/** first: ms until the first idle (default IDLE_MS): the clock starts as if IDLE_MS - first already passed */
export const idleClock = (now, first = IDLE_MS) => ({ last: now - (IDLE_MS - first), idle: false });
/** Activity at now: true = counted (the clock restarted); throttled while awake, always counted when idle */
export function idleAct(c, now) {
  if (!c.idle && now - c.last < THROTTLE_MS) return false;
  c.last = now;
  c.idle = false;
  return true;
}
/** Timer check at now: ms left until idle (> 0: check again then), 0 = idle now */
export function idleTick(c, now) {
  const left = c.last + IDLE_MS - now;
  if (left <= 0) {
    c.idle = true;
    return 0;
  }
  return left;
}
/** Hide the details? s: { playing (trailer on screen, not paused), idle, hover (mouse on the details),
 *  hold (focus on a detail that would hide: a genre / crew link) } */
export const hush = (s) => !!(s && s.playing && s.idle && !s.hover && !s.hold);
