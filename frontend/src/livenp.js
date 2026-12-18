// dev125: pure rules of native live (livenative.js, lazy TV-only chunk; livenative125.test.js).
import { BEHIND } from './liveseek.js';

export const PAUSE_MS = 15000; // play after a longer pause: fresh open (the server job idles 20 s without loads), as hls.js
export const TRIES = 5; // retry ladder (reopen after 1 s x tries), as hls.js

/** open command fields for channel cid (NativeVideo.open): live point start, latency from the preset {sync, max} (s). */
export function liveOpen({ cid, v, s, q = '', lat, night = 'off', av = 0, ao = false, title = '', aspect, pt, afr }) {
  const o = {
    path: `/api/live/${cid}/index.m3u8?v=${v}&s=${s}${q}`,
    kind: 'live',
    fmt: 'hls',
    live: true,
    latency: Math.round(lat.sync * 1000),
    latencyMax: Math.round(lat.max * 1000),
    title,
    fx: { night, av },
    fps: null, // the app reads / measures it (AFR setting VOD + live)
    vOff: !!ao,
  };
  if (aspect !== undefined) o.aspect = aspect; // dev132: npVer 8 only (the channel's picture shape)
  // 1.2.1-dev1: server TV config (tvcfg.js ptAfr): npVer 10 only, callers pass undefined to older apps
  if (pt !== undefined) o.pt = pt;
  if (afr !== undefined) o.afr = afr;
  return o;
}

/** Seek bar window (s) from the app's pos: seekable [start, end], edge = live point (-1 unknown = end); null = none
 * yet. dvr = rewound (cur more than BEHIND behind the live point). Same shape as player.svelte.js liveState(). */
export function natWin(start, end, edge, cur) {
  if (!(end > start)) return null;
  const live = edge >= 0 ? Math.min(end, Math.max(start, edge)) : end;
  return { start, live, cur, dvr: cur < live - BEHIND };
}

const STOP = new Set(['busy', 'limit', 'cooldown', 'recording']);
const NET = new Set(['network', 'source', 'behind_live']);
const json = (b) => {
  try {
    const o = JSON.parse(b || '');
    return o && typeof o === 'object' ? o : null;
  } catch {
    return null;
  }
};

/**
 * The app's error (facade .error: code, http, body, first, off) -> what the tile does:
 * {act: 'web'} engine failure / native off: hls.js for this channel this session; {act: 'stop', why} overlay text
 * (why = server JSON reason of a 502 / 503, as hls.js); {act: 'retry', eng} reopen after 1 s x tries.
 * tries = retries so far; eng = engine errors after the first frame on this channel (the 2nd -> web).
 * first = no native frame yet on this channel session (a retry reopen after frames is not a first).
 */
export function errAct(e, { tries = 0, eng = 0 } = {}) {
  const code = typeof e?.code === 'string' ? e.code : 'unknown';
  if (e?.off || code === 'disabled') return { act: 'web', why: 'off' };
  if (code === 'origin') return { act: 'web', why: 'err' };
  if (code === 'http') {
    const h = +e.http || 0;
    const why = h === 502 || h === 503 ? json(e.body) : null;
    return { act: STOP.has(why?.reason) || tries >= TRIES ? 'stop' : 'retry', why };
  }
  if (e?.first) return { act: 'web', why: 'err' };
  if (NET.has(code)) return { act: tries >= TRIES ? 'stop' : 'retry', why: null };
  if (eng >= 1) return { act: 'web', why: 'err' };
  return { act: tries >= TRIES ? 'stop' : 'retry', why: null, eng: true };
}

/** Play pressed on a paused native tile: true = fresh open (the app stopped by itself, or paused > PAUSE_MS). */
export const reopen = (gone, pausedAt, now) => !!gone || (pausedAt > 0 && now - pausedAt > PAUSE_MS);
