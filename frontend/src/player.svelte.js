// App-wide player store. Up to 4 tiles, each with its own <video> and
// hls.js instance. Elements live in Player.svelte and are never remounted.
// One ACTIVE tile has sound and the saved volume; others are muted.
// P.ch / P.paused mirror the active tile for the rest of the app.
// hls.js/light: no subtitles/alt audio/DRM, not used by live TS. Own chunk,
// kept off page load: fetched on first play, or prefetched once the page is
// idle (after load) so the first play is still instant. The full build (its CEA-608/708 captions) loads
// only when the viewer turns captions on for a channel (live subtitles start off: livesubs.js).
import { S, LATENCY, isPicked } from './settings.svelte.js';
import { latFor, codecsAudioOnly, levelsAudioOnly } from './livelat.js';
import { liveQuery } from './livetracks.js';
import { liveCc, liveSubOf, endLiveSub } from './livesubs.js';
import { TV, zoom } from './tv.js';
import { liveBack } from './tvbuf.js';
import { startLevel, keepsLevel } from './tvvol.js';
import { t as tt } from './i18n.svelte.js';
import { validSpot, toggleSpot, spotAfterLayout, spotAfterClose } from './spotlight.js';
import { wakeAct, WAKE_MS, bgAct, BG_TICK } from './wake.js';
import { applyAspect, aspectOf } from './aspect.js';
import { nightStart } from './nightpref.js';
import { aoStart, aoRegister } from './audioonly.svelte.js';
import { srcOf, sameSrc } from './srcline.js';
import { liveTarget, seekAct } from './liveseek.js';
import { castKind, castAlt } from './cast.svelte.js';
import { natOk, engineStep, afterPaint, natBack, backStart } from './livegate.js';
import { ffSend } from './ffmetric.js'; // 1.2.1-dev1 first-frame metric (paired TV only)

let Hls = null;
let hlsP = null;
let full = false; // Hls is the full build
let pFull = false; // hlsP loads the full build
export const hlsFull = () => full;
export function loadHls(want = false) {
  if (hlsP && (pFull || !want)) return hlsP;
  pFull = want;
  const p = (hlsP = (want ? import('hls.js') : import('hls.js/light')).then(
    (m) => {
      if (want || !full) (full = want), (Hls = m.default); // a late light build never replaces the full one
      return Hls;
    },
    (e) => {
      if (hlsP === p) hlsP = null; // let the next play retry the fetch
      throw e;
    }
  ));
  return p;
}
export const PRE_TV = 5000; // ms after load: TV hls.js preload (Home paints and settles first), then on idle
if (typeof window !== 'undefined') {
  let done = false, t = 0;
  const go = () => {
    if (done) return;
    done = true;
    clearTimeout(t);
    removeEventListener('focusin', warm, true);
    const pre = () => loadHls().catch(() => {});
    window.requestIdleCallback ? requestIdleCallback(pre, { timeout: 2500 }) : setTimeout(pre, 1500);
  };
  // Phase 2: TV starts on Home (no guide paint any more): hls.js stays out of the first paint. Preload PRE_TV
  // after load, or earlier when focus lands on a live link (Home Live row card, #/live/<id>): the user is heading
  // for live. One capture listener, removed once done. Web: on load as before (play() loads it anyway).
  const warm = (e) => e.target?.closest?.('a[href^="#/live/"]') && go();
  if (TV) addEventListener('focusin', warm, true);
  const start = () => (TV ? (t = setTimeout(go, PRE_TV)) : go());
  if (document.readyState === 'complete') start();
  else window.addEventListener('load', start, { once: true });
}

// Tiles cap (Settings tab: 1, 2 or 4)
export const maxTiles = () => S.maxTiles;
const N = 4;

// TV multiview (MvTv.svelte, lazy TV chunk): no layout buttons, the layout follows how many tiles have a
// channel. P.layout = the cap (tiles a channel may go into); order = tile indices in screen order (newest
// last, move mode swaps), saved with the tiles; cur = the cursor tile in the full-screen grid; pick = the
// guide picks channels for multiview ({ tile: -1 add / i change tile i, id: first channel }).
export const MV = $state({ order: [0, 1, 2, 3], cur: 0, pick: null });
// Hooks the lazy TV chunks set: key(e, target, onBar) -> true used / false not mine, stop / undefined go on
// (Player.svelte TV keys); pick(ch) = OK on a guide channel in pick mode.
export const mvHook = { key: null, pick: null, cur: null, up: null }; // cur: cursor tile for the next grid open

export const P = $state({
  ch: null, // active tile's channel
  paused: true, // active tile paused
  active: 0,
  layout: 1, // 1, 2 or 4 tiles
  spot: -1, // spotlight tile index (drawn larger), -1 = none; audio stays on the active tile
  floating: false, // user popped out while on the Live page
  dockEl: null, // Live page dock target (null on other routes)
  handled: null, // last routed channel id acted on
  muted: false,
  volume: 0.5,
  dockH: null, // docked preview height px; null = page default
  off: true, // no dock/preview until a channel starts or is exited: guide takes the whole Live tab (not saved)
  full: false, // TV mode: the live player fills the screen (CSS, not the Fullscreen API; Player.svelte)
  ctl: 0, // TV mode: bump to bring up the live control bar (Guide: OK on the playing channel)
  fullFrom: null, // dev142: TV full screen opened by a #/live/<ch>/full route: the hash before it (Back goes there, livefull.js fullBack)
});

// dev142: the airing programme (and the next few) of the live channel, kept by the guide when it unmounts, for the
// TV mini player caption (Player.svelte) on other pages: [{t, s, e}] (ms). id = its channel. No fetch.
class LiveNow {
  id = $state(null);
  list = $state.raw([]);
}
export const LNOW = new LiveNow();

// Channel up/down (TV remote: CH+/-, Up/Down in full screen). The Live page lends its step function
// (next / previous channel of its current group or search); null on other pages.
// dev109: group() / setGroup(g) / now(id) = the guide's group and airing programme for the TV channel list (ChanList.svelte)
export const zap = { step: null, group: null, setGroup: null, now: null };

// Per-tile reactive state
// autoMuted: autoplay with sound was refused, playing muted until a tap
// ch is $state.raw: the channel object is stored as is (no proxy copy), so
// identity checks like T[i].ch === ch hold for the guide's raw channel list.
class Tile {
  ch = $state.raw(null);
  error = $state('');
  blocked = $state(false);
  autoMuted = $state(false);
  wait = $state(false); // live stalled > STALL_MS while meant to play: "Reconnecting..." chip
  load = $state(false); // dev129: start screen (Loader.svelte) until the first frame; cleared with the slow watch
  slow = $state(false); // cold start with no picture after SLOW_MS: "Still trying" note + Retry (no endless spinner)
  rec = $state.raw(null); // dev97: start refused because a recording holds the slot: { id, title } (Stop recording)
  src = $state.raw(null); // while slow: { n, m } = Dispatcharr source n of m (GET /api/live/<id>/source), else null
}
const STALL_MS = 3000;
export const SLOW_MS = 15000;
export const T = Array.from({ length: N }, () => new Tile()); // fixed length, never replaced

// Per-tile runtime (not reactive)
const R = Array.from({ length: N }, () => ({
  video: null,
  ffT: 0, // 1.2.1-dev1: hls.js channel start (performance.now) until its first 'playing' (ffmetric.js), 0 = none
  hls: null,
  token: 0,
  attempts: 0,
  tries: 0,
  wasPaused: false,
  pausedAt: 0,
  cur: null, // channel id this tile is registered on with the server
  pend: null, // channel waiting for the hls.js chunk
  ac: null, // AbortController for this start's media listeners
  dvr: false, // user seeked back: hls.js live catch-up is off until LIVE
  back: null, // dev143: {id, s} a native rewound spot handed to the next hls.js start of channel id (older app)
  wait: 0, // TV: staggered start pending (resumeOthers)
  slow: 0, // cold start timer (watchSlow)
  sp: 0, // source line poll while the "Still trying" note shows (srcPoll)
  sid: '', // start id: new per user start, kept by rebuilds/retries (server cool-down key)
  cool: false, // stopped by the server cool-down: started again when the page is visible
  bg: {}, // background audio watch state (wake.js bgAct)
  lat: null, // dev136: live delay { sync, max } of this start (livelat.js)
  nv: null, // dev125: the TV app's native player facade while this tile plays on it (livenative.js), else null
}));
let SID = 0;

// Server-side viewer ids: one per tile per page load
const PAGE = Math.random().toString(36).slice(2, 10);
const vid = (i) => `${PAGE}${i}`;
export const tileVid = vid; // dvr.svelte.js: a slot ask answer names the tile it would stop

// Tell the server this tile stopped watching r.cur, so the provider
// connection is freed after a short grace instead of an idle timeout.
function release(i, beacon = false) {
  const r = R[i];
  if (r.cur == null) return;
  const url = `/api/live/${r.cur}/release?v=${vid(i)}`;
  if (beacon) {
    // page hide: keep r.cur, a bfcache restore re-registers on its next playlist load
    if (!navigator.sendBeacon?.(url)) fetch(url, { method: 'POST', keepalive: true }).catch(() => {});
    return;
  }
  endLiveSub(r.cur); // the channel session ends: a captions pick on it goes (livesubs.js)
  r.cur = null;
  fetch(url, { method: 'POST', keepalive: true }).catch(() => {});
}
addEventListener('pagehide', () => R.forEach((_, i) => release(i, true)));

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

// sound level: web = the saved one (zapp.volume), TV = 1.0 unmuted, nothing read or saved (tvvol.js)
const vol = startLevel(TV, TV ? null : load('zapp.volume', { volume: 0.5, muted: false }));
P.volume = vol.volume;
P.muted = vol.muted;
P.dockH = load('zapp.dockH', null);
P.layout = [1, 2, 4].includes(load('zapp.layout', 1)) ? Math.min(load('zapp.layout', 1), maxTiles()) : 1;
if (TV) P.layout = maxTiles(); // TV: the cap, the layout follows the tile count
P.spot = validSpot(load('zapp.spot', -1), P.layout);

// Saved channel ids of all tiles + active index (restored by the Live page)
export const savedTiles = load('zapp.tiles', { ids: [], active: 0 });
if (savedTiles.active >= 0 && savedTiles.active < P.layout) P.active = savedTiles.active;
if (TV) {
  const o = savedTiles.order;
  if (Array.isArray(o) && o.length === N && [...o].sort().join() === '0,1,2,3') MV.order = o;
}

function persistTiles() {
  save('zapp.tiles', TV ? { ids: T.map((t) => t.ch?.id ?? null), active: P.active, order: MV.order } : { ids: T.map((t) => t.ch?.id ?? null), active: P.active });
}
export const saveTiles = () => persistTiles();

function sync() {
  P.ch = T[P.active].ch;
  const v = R[P.active].nv || R[P.active].video;
  P.paused = v ? v.paused : true;
}

function applyAudio(i) {
  const r = R[i];
  const v = r.video;
  if (!v) return;
  T[i].autoMuted = false;
  if (i === P.active) {
    v.volume = P.volume;
    v.muted = P.muted;
  } else v.muted = true;
  if (!r.hls) return;
  r.hls.config.backBufferLength = i === P.active ? BACK_ACTIVE : MUTED.back;
  if (TV) r.hls.config.maxBufferLength = i === P.active ? 30 : MUTED.ahead; // read per fragment: no reload
}

// Undo an autoplay mute: back to the saved volume/mute
export function unmuteAuto(i = P.active) {
  if (T[i].autoMuted) applyAudio(i);
}

export function attach(i, el) {
  const r = R[i];
  r.video = el;
  applyAudio(i);
  const w = want[i];
  if (w) (want[i] = null), setTimeout(() => R[i].video && playIn(i, w.ch, w.rebuild)); // after the mount flush
  // Jump recorder: last 50 seek/stall events, read with zappJumps() in the console (cheap: no DOM, no network)
  let lastT = 0;
  const note = (what) => {
    const h = R[i].hls;
    const b = el.buffered;
    const log = (window.__zj ||= []);
    log.push({
      at: new Date().toLocaleTimeString(),
      tile: i + 1,
      ch: T[i].ch?.id,
      what,
      from: +lastT.toFixed(1),
      to: +el.currentTime.toFixed(1),
      ahead: b.length ? +(b.end(b.length - 1) - el.currentTime).toFixed(1) : 0,
      latency: h?.latency != null ? +h.latency.toFixed(1) : null,
      dvr: !!R[i].dvr,
      tries: R[i].tries,
    });
    if (log.length > 50) log.shift();
  };
  window.zappJumps = () => console.table(window.__zj || []);
  el.addEventListener('timeupdate', () => (lastT = el.currentTime));
  el.addEventListener('seeking', () => {
    if (Math.abs(el.currentTime - lastT) > 1) note('seeking');
    onSeek(i);
  });
  el.addEventListener('waiting', () => note('waiting'));
  el.addEventListener('emptied', () => note('emptied'));
  // captions/subtitles the player exposes: off unless the viewer turned them on for this channel (livesubs.js)
  el.textTracks?.addEventListener('addtrack', () => import('./livetext.js').then((m) => m.applyText(el, liveSubOf(T[i].ch?.id))));
  el.addEventListener('volumechange', () => {
    if (i !== P.active) return;
    if (T[i].autoMuted) {
      if (el.muted) return; // autoplay fallback mute: never saved
      T[i].autoMuted = false;
    }
    if (!keepsLevel(TV)) return; // TV: no level kept (the TV sets the volume)
    P.volume = el.volume;
    P.muted = el.muted;
    save('zapp.volume', { volume: el.volume, muted: el.muted });
  });
  // Stall chip: the server rides out upstream gaps (silence reconnect, next stream); show it only on a real
  // stall (the ~12 s live buffer ran dry), never while paused or for a short rebuffer.
  const unstall = () => {
    clearTimeout(r.stall);
    r.stall = 0;
    if (T[i].wait) T[i].wait = false;
  };
  el.addEventListener('waiting', () => {
    if (r.stall || el.paused || !T[i].ch || !r.played) return; // a cold start is no reconnect
    r.stall = setTimeout(() => {
      r.stall = 0;
      if (el.paused || !T[i].ch || T[i].error) return;
      T[i].wait = true;
    }, STALL_MS);
  });
  el.addEventListener('playing', () => {
    if (r.ffT) ffSend({ eng: 'web', kind: 'live', ff: Math.round(performance.now() - r.ffT) }); // fire-and-forget
    r.ffT = 0;
    r.played = true;
    unstall();
    unslow(i);
  });
  el.addEventListener('emptied', () => {
    if (r.nv) return; // dev125: emptied for the native player (livenative.js)
    unstall();
    // dev89: a stop / fatal error empties the element (load(): paused turns true with no 'pause' event), so
    // P.paused would stay false and the page would think live still plays (title page trailers never started)
    if (i === P.active) P.paused = el.paused;
  });
  el.addEventListener('pause', () => {
    if (r.nv) return;
    unstall();
    r.wasPaused = true;
    r.pausedAt = Date.now();
    r.hls?.stopLoad(); // no polling while paused: server frees the slot after its idle time
    if (i === P.active) P.paused = true;
  });
  el.addEventListener('play', () => {
    if (i === P.active) P.paused = false;
    T[i].blocked = false;
    resume(i);
  });
}

// Cold start watch: one timer per start (rebuilds keep it), cleared by the first 'playing', an error, a new
// channel or stop. No polling.
function unslow(i) {
  clearTimeout(R[i].slow);
  clearTimeout(R[i].sp);
  R[i].slow = R[i].sp = 0;
  if (T[i].slow) T[i].slow = false;
  if (T[i].src) T[i].src = null;
  if (T[i].load) T[i].load = false;
}
function watchSlow(i, ch) {
  unslow(i);
  R[i].slow = setTimeout(() => {
    R[i].slow = 0;
    if (!R[i].played && T[i].ch === ch && !T[i].error && !T[i].blocked && !R[i].wasPaused) {
      T[i].slow = true;
      srcPoll(i, ch);
    }
  }, SLOW_MS);
}
// "Source n of m" under the note: one small call now, then every SRC_MS while the note shows (Dispatcharr may
// move to its next stream meanwhile). Stops with unslow (playing, error, new channel, stop).
const SRC_MS = 6000;
function srcPoll(i, ch) {
  fetch(`/api/live/${ch.id}/source`)
    .then((r) => (r.ok ? r.json() : null))
    .catch(() => null)
    .then((d) => {
      if (!T[i].slow || T[i].ch !== ch) return;
      const v = srcOf(d);
      if (!sameSrc(T[i].src, v)) T[i].src = v;
      clearTimeout(R[i].sp);
      R[i].sp = setTimeout(() => T[i].slow && T[i].ch === ch && srcPoll(i, ch), SRC_MS);
    });
}

// Autoplay with a per-start token so stale retries are ignored. AbortError
// (load swap / element move) is normal: retry shortly. The play overlay shows
// only when autoplay is refused with no user activation yet, or after retries.
function unblockOnClick() {
  const go = () => {
    removeEventListener('pointerdown', go, true);
    removeEventListener('keydown', go, true);
    T.forEach((t, i) => {
      if (t.autoMuted) unmuteAuto(i);
      if (t.blocked) tryPlay(i);
    });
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
      // Sound refused: play muted with a "tap to unmute" chip (not saved)
      if (e?.name === 'NotAllowedError' && !r.video.muted) {
        T[i].autoMuted = true;
        r.video.muted = true;
        unblockOnClick();
        return tryPlay(i, my);
      }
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
  want[i] = null; // a stop before the Player mounted drops the queued start
  if (r.nv) NL.off(i);
  unslow(i);
  r.token++;
  r.ac?.abort();
  r.ac = null;
  release(i);
  if (r.hls) r.hls.destroy();
  r.hls = null;
  if (r.video) {
    r.video.removeAttribute('src');
    r.video.load();
  }
}

// Server 502 body {reason, status, detail} -> overlay text
function reasonText(why) {
  if (!why?.reason) return '';
  if (why.reason === 'busy') return tt('player.err.busy');
  if (why.reason === 'limit') return tt('player.err.limit', { max: why.max ?? 2 });
  if (why.reason === 'cooldown') return tt('player.err.cooldown');
  if (why.reason === 'recording') return tt('player.err.recording', { title: why.title || '?' });
  if (why.reason === 'no data') return tt('player.err.noData');
  return (why.status ? tt('player.err.sourceHttp', { status: why.status }) : tt('player.err.source')) + (why.detail ? `: ${why.detail}` : '');
}
function serverReason(d) {
  try {
    return JSON.parse(d.networkDetails?.responseText || '');
  } catch {
    return null;
  }
}

// Live delay preset (Settings tab), read at each channel start. dev136: a music / audio-only channel (seen by
// hls.js: no video track) uses 'safe' unless the viewer picked a delay (livelat.js); remembered per channel for
// this page load, so the next start of that channel sits there from the start.
const AUD = new Set(); // channel ids found audio-only
const latOf = (id) => latFor(LATENCY, S.liveLatency, isPicked('liveLatency'), AUD.has(id));
const LIVE_SYNC = (r) => (r?.lat ?? latOf(r?.cur)).sync;
const LIVE_MAX = (r) => (r?.lat ?? latOf(r?.cur)).max;
// s of played video kept for instant rewind. Older parts of the server window (LIVE_DVR_SECONDS, 10 min) reload
// from Zapp's tmpfs on a seek (no upstream cost): a window-sized back buffer would hold ~400-700 MB of media in
// the browser (over Chrome's source buffer quota, too much for a 1 GB TV stick). The seek bar range follows the
// playlist (liveWin), so it grows with the window by itself.
const BACK_ACTIVE = liveBack(TV); // dev107: TV 30 s, web 60 s (tvbuf.js)
// Muted (multiview) tiles: TV keeps less buffer (memory of a 1 GB stick, decoder feed), the web as before
const MUTED = TV ? { ahead: 10, back: 4 } : { ahead: 20, back: 10 };

// Phase 2: the Player chunk mounts lazily (Live visit / idle 1.5 s web, 6 s TV). A start asked before tile i has
// its <video> (mini player, reminder, channel link from another page) waits here: the newest ask per tile,
// replayed once by attach(). NEED_PLAYER asks App.svelte to load + mount the Player now.
const want = [];
export const NEED_PLAYER = 'zappneedplayer';

// Start channel ch in tile i (rebuild = retry after error, keeps try count)
export function playIn(i, ch, rebuild = false) {
  const r = R[i];
  const video = r.video;
  if (!video) {
    if (!ch) return;
    want[i] = { ch, rebuild };
    if (typeof window !== 'undefined') dispatchEvent(new Event(NEED_PLAYER));
    return;
  }
  P.off = false;
  const cc = liveCc(ch.id); // captions turned on for this channel (session): the full build reads them
  // dev125: TV full screen, one tile, TV app with native live (npVer 7): the app's Media3 player (livenative.js)
  // dev143: out of full screen a tile already on native stays there (a zap in the dock / mini card) when the app
  // draws into a box (npVer 9); else hls.js as before
  if (TV && natOk({ tv: TV, full: P.full, i, active: P.active, tiles: T, cc, web: NWEB.has(ch.id), app: window.ZappApp, keep: !!r.nv })) return natIn(i, ch, rebuild);
  if (r.nv) NL.off(i); // native left (Back to dock, multiview, captions): the app stops, the channel stays registered
  if (!Hls || (cc && !full)) {
    // Very first start before the player chunk arrived (usually a few ms)
    r.pend = ch;
    T[i].ch = ch;
    if (i === P.active) sync();
    loadHls(cc).then(
      () => {
        if (r.pend !== ch || T[i].ch !== ch) return;
        r.pend = null;
        // non-active tiles run only while docked (resumeOthers starts them later); TV: in the side spot too
        if (i !== P.active && !TV && !(P.dockEl && !P.floating)) return;
        playIn(i, ch, rebuild);
      },
      () => r.pend === ch && (T[i].error = tt('player.err.load'))
    );
    return;
  }
  const my = prep(i, ch, rebuild);
  r.ffT = rebuild ? 0 : performance.now(); // a new channel on hls.js (a retry / engine switch is no zap number)
  applyAspect(video, aspectOf(`ch:${ch.id}`)); // picture shape kept per channel (toolbox)
  nightStart(video); // dev93: the profile's night preset (Off: one compare, nothing loaded)
  const ac = (r.ac = new AbortController());
  const src = `/api/live/${ch.id}/index.m3u8?v=${vid(i)}&s=${r.sid}${liveQuery(ch.id)}`;
  applyAudio(i);
  r.lat = latOf(ch.id);
  if (Hls.isSupported()) {
    const small = i !== P.active;
    const sync = r.lat.sync;
    const h = (r.hls = new Hls({
      // Upstream TS arrives in bursts with gaps up to ~8 s, so sit ~12 s
      // behind the newest segment to ride them out; past 20 s jump back.
      liveSyncDuration: sync,
      liveMaxLatencyDuration: r.lat.max,
      maxLiveSyncPlaybackRate: 1, // no speed-up catch-up (it drained the buffer)
      lowLatencyMode: false,
      maxBufferLength: small ? MUTED.ahead : 30,
      backBufferLength: small ? MUTED.back : BACK_ACTIVE,
      // full build: read CEA-608/708 captions only on a channel the viewer turned them on for (off = no
      // caption parsing work per segment); the light build has none anyway
      enableCEA708Captions: cc,
    }));
    // Cold start: the first playlist is short, so start near its end
    // (length - 2 s) instead of its very start; then back to the normal 12 s.
    let first = true;
    const back = r.back?.id === ch.id ? r.back.s : 0; // dev143: native -> hls.js handoff while rewound
    r.back = null;
    h.on(Hls.Events.LEVEL_LOADED, (_, d) => {
      if (!first) return;
      first = false;
      const to = back > 0 ? backStart(d.details, sync, back) : null;
      if (to != null) return setDvr(r, true), h.startLoad(to); // no snap back to live; the start fragment there
      const t = d.details.totalduration - 2;
      if (t < sync) h.targetLatency = Math.max(2, t);
    });
    let run = false; // first fragment in: the cold start target is over
    h.once(Hls.Events.FRAG_BUFFERED, () => ((run = true), (h.targetLatency = r.lat.sync)));
    // dev136: audio-only found after the start (first fragment's tracks, or CODECS in the playlist): move only the
    // live targets, no restart. A bigger target never seeks back (no speed-up either): the start is not held,
    // silences just stop snapping to live at 20 s. Once per start (not per fragment).
    const audioOnly = () => {
      if (h !== r.hls || AUD.has(ch.id)) return;
      AUD.add(ch.id);
      const l = latOf(ch.id);
      if (l === r.lat) return; // picked delay: as is
      r.lat = l;
      if (!r.dvr) h.config.liveMaxLatencyDuration = l.max;
      if (run) h.targetLatency = l.sync;
    };
    h.once(Hls.Events.BUFFER_CODECS, (_, d) => codecsAudioOnly(d) && audioOnly());
    h.on(Hls.Events.FRAG_BUFFERED, () => (r.tries = 0));
    h.on(Hls.Events.ERROR, (_, d) => {
      console.warn('hls', `tile ${i + 1}`, d.type, d.details, d.response?.code ?? '', d.fatal ? 'fatal' : '');
      if (!d.fatal || h !== r.hls) return;
      const code = d.response?.code;
      const why = code === 502 || code === 503 ? serverReason(d) : null;
      // Busy provider: retrying fast only fights for the same slot. Live limit / cool-down: the server started
      // nothing; retrying only asks again (the viewer closes a stream or presses Retry)
      // dev97 recording: a DVR recording holds the slot (Stop recording / Cancel on the overlay)
      const stop = why?.reason === 'busy' || why?.reason === 'limit' || why?.reason === 'cooldown' || why?.reason === 'recording';
      if (why?.reason === 'cooldown') r.cool = true;
      if (stop || r.tries++ >= 5) {
        h.destroy();
        r.hls = null;
        T[i].error = reasonText(why) || `${d.type}: ${d.details}${code ? ` (HTTP ${code})` : ''}`;
        T[i].rec = why?.reason === 'recording' && Number.isInteger(why.rec) ? { id: why.rec, title: why.title || '' } : null;
        unslow(i);
        return;
      }
      if (d.type === Hls.ErrorTypes.MEDIA_ERROR) return h.recoverMediaError();
      // Network/manifest/level errors (e.g. stale playlist after a server
      // restart): rebuild from scratch with a growing delay.
      setTimeout(() => h === r.hls && T[i].ch === ch && playIn(i, ch, true), 1000 * r.tries);
    });
    h.on(Hls.Events.MANIFEST_PARSED, (_, d) => (levelsAudioOnly(d?.levels) && audioOnly(), i === P.active && aoStart(h), tryPlay(i, my))); // dev110 audio only: level
    // dev113: Safari AirPlay source next to hls.js's MMS (runs after hls.js's own handler, also on recover)
    if (castKind === 'air') h.on(Hls.Events.MEDIA_ATTACHING, () => castAlt(video, src));
    h.loadSource(src);
    h.attachMedia(video);
  } else {
    // Native HLS (Safari): no hls.js error events, so watch the element
    video.addEventListener(
      'error',
      () => {
        if (my !== r.token) return;
        const err = video.error;
        if (r.tries++ < 3) return setTimeout(() => my === r.token && playIn(i, ch, true), 1500 * r.tries);
        T[i].error = err ? tt('player.err.media', { code: err.code, msg: err.message ? `: ${err.message}` : '' }) : tt('player.failed');
      },
      { signal: ac.signal }
    );
    video.addEventListener('playing', () => (r.tries = 0), { signal: ac.signal });
    video.src = src;
  }
  video.addEventListener('canplay', () => video.paused && tryPlay(i, my), { once: true, signal: ac.signal });
  applyAudio(i);
  tryPlay(i, my);
  if (i === P.active) sync();
  persistTiles();
}

// Tile i takes ch (both engines): zap release, server ids, state reset, old hls.js gone. -> the new start token
function prep(i, ch, rebuild) {
  const r = R[i];
  r.pend = null;
  r.dvr = false;
  if (r.cur != null && r.cur !== ch.id) {
    release(i); // zap: free the old channel now
    // the <video> is kept: a captions track the old channel showed must not show on this one
    for (const t of r.video.textTracks || []) if (t.mode === 'showing') t.mode = 'disabled';
  }
  r.cur = ch.id;
  T[i].ch = ch;
  T[i].blocked = false;
  T[i].error = '';
  T[i].rec = null;
  if (!rebuild || !r.sid) {
    r.sid = `${PAGE}${i}${(++SID).toString(36)}`;
    r.cool = false;
  }
  if (!rebuild) {
    r.tries = 0;
    r.played = false;
    T[i].wait = false;
    watchSlow(i, ch);
    T[i].load = true;
  }
  if (r.hls) r.hls.destroy();
  r.hls = null;
  r.ac?.abort();
  r.ac = null;
  r.wasPaused = false;
  r.attempts = 0;
  return ++r.token;
}

// dev125: native live (TV only). NL = livenative.js once loaded; NWEB = channels moved to hls.js this session
// (native failed on them). An engine switch keeps the registration (same channel, same v= + s=: no release).
let NL = null;
const NWEB = new Set();
function natIn(i, ch, rebuild) {
  const r = R[i];
  if (!NL) {
    r.pend = ch;
    T[i].ch = ch;
    if (i === P.active) sync();
    import('./livenative.js')
      .then(
        (m) => (m.init({ R, T, P, NWEB, vid, playIn, unslow, reasonText, STALL_MS }), (NL = m)),
        () => NWEB.add(ch.id) // chunk failed: this channel plays on hls.js
      )
      .then(() => r.pend === ch && T[i].ch === ch && playIn(i, ch, rebuild));
    return;
  }
  prep(i, ch, rebuild);
  r.ffT = 0; // native: nativeplay.js sends from the app's stats
  NL.start(i, ch, rebuild);
  if (i === P.active) sync();
  persistTiles();
}
/** Full screen entered / left, a 2nd tile came or went, dock <-> mini card (Player.svelte): the sound tile changes engine
 * if the gate says so (dev143: or its native picture moves to the new box). */
export function natSync() {
  const i = P.active;
  const ch = T[i].ch;
  const r = R[i];
  if (!TV || !ch || P.off || T[i].error || r.pend) return;
  const step = engineStep(natOk({ tv: TV, full: P.full, i, active: i, tiles: T, cc: liveCc(ch.id), web: NWEB.has(ch.id), app: window.ZappApp, keep: !!r.nv }), r.nv);
  if (step === 'native') return playIn(i, ch, true);
  // dev143 (npVer 9): still native = full screen in / out or the box moved: the app's picture follows (cmd rect),
  // nothing stops or restarts, the spot and the sound go on
  if (!step) return r.nv && NL.place(i);
  if (step !== 'web') return;
  // dev143: older app: a rewound spot goes along (hls.js starts that far behind its live point, natBack)
  r.back = natBack(NL.state(r.nv), ch.id);
  // dev142: Back out of native full screen. The app stops now (the page shows again in this frame, focus can land),
  // hls.js starts after that frame painted (its cold start used to hold the Back frame on a slow stick); the dock's
  // start screen (logo) covers the gap instead of a black box. A newer start (full screen again, a zap) wins (token).
  NL.off(i);
  T[i].load = true;
  const tok = r.token;
  afterPaint(() => r.token === tok && !r.nv && T[i].ch === ch && !P.off && !T[i].error && !r.hls && playIn(i, ch, true));
}
export const activeNp = () => R[P.active].nv; // Toolbox native rows (live)

// Load a channel into the active tile
export function play(ch) {
  playIn(P.active, ch);
}

// Resume after pause. Long pause: the server has likely stopped the
// channel (idle), so start fresh. Short pause: reload, jump to live edge if
// the window moved past us.
function resume(i) {
  const r = R[i];
  if (!r.hls || !r.wasPaused || !T[i].ch) return; // native HLS recovers via its error listener
  r.wasPaused = false;
  if (Date.now() - r.pausedAt > 15000) return playIn(i, T[i].ch, true);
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
  history.replaceState(history.state, '', h);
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

// Spotlight (multiview): CSS only, the same video elements keep playing
function setSpot(i) {
  if (P.spot === i) return;
  P.spot = i;
  save('zapp.spot', i);
}
export function toggleSpotlight(i = P.active) {
  const n = toggleSpot(P.spot, i, P.layout);
  if (n >= 0 && !T[n].ch) return; // empty tile: nothing to spotlight
  setSpot(n);
}

export function closeTile(i = P.active) {
  setSpot(spotAfterClose(P.spot, i));
  stopHls(i);
  T[i].ch = null;
  T[i].error = '';
  T[i].rec = null;
  T[i].blocked = false;
  if (i === P.active) {
    // TV: sound goes to the newest tile left (last in screen order)
    const next = TV ? [...MV.order].reverse() : Array.from({ length: P.layout - 1 }, (_, k) => (i + k + 1) % P.layout);
    for (const j of next) {
      if (j < P.layout && T[j].ch) {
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

// Exit: stop every tile, free their server slots, close the player. The
// guide then fills the Live tab until a channel is started again.
export function exit() {
  for (let i = 0; i < N; i++) {
    stopHls(i);
    R[i].pend = null;
    R[i].dvr = false;
    Object.assign(T[i], { ch: null, error: '', rec: null, blocked: false, autoMuted: false, wait: false });
  }
  P.active = 0;
  setSpot(-1);
  if (TV) MV.order = [0, 1, 2, 3];
  P.floating = false;
  P.off = true;
  P.full = false;
  sync();
  savedTiles.ids = []; // a later Live page mount must not restore them
  persistTiles();
  setHash();
  P.handled = null; // the same channel can be started again from its link
}

// Mini player close = close the active tile
export const close = () => closeTile(P.active);

export function setLayout(n) {
  if (![1, 2, 4].includes(n) || n > maxTiles()) return;
  P.layout = n;
  save('zapp.layout', n);
  setSpot(spotAfterLayout(P.spot, n));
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

// Tiles cap lowered (Settings tab): shrink the layout to the largest allowed. TV: P.layout = the cap.
export function fitTiles() {
  if (TV) return P.layout !== maxTiles() && setLayout(maxTiles());
  if (P.layout <= maxTiles()) return;
  setLayout(maxTiles() >= 2 ? 2 : 1);
}

// Non-active tiles run only while docked on the Live page
export function suspendOthers() {
  for (let i = 0; i < N; i++) if (i !== P.active && R[i].hls) stopHls(i);
}
export function resumeOthers() {
  let k = 0;
  for (let i = 0; i < P.layout; i++) {
    const ch = T[i].ch;
    if (i === P.active || !ch || R[i].hls) continue;
    if (!TV) playIn(i, ch);
    else if (!R[i].wait && !T[i].error) {
      // TV: 300 ms apart, once (a failed tile waits for OK: no auto-retry against a busy provider)
      R[i].wait = setTimeout(() => {
        R[i].wait = 0;
        if (T[i].ch === ch && !R[i].hls && i !== P.active) playIn(i, ch);
      }, ++k * 300);
    }
  }
}

// TV multiview, one tile full screen: the others pause (no loading, kept mounted) and play on again after
export function holdTile(i, on) {
  const r = R[i];
  if (!r.video || !T[i].ch) return;
  if (on) return r.token++, r.video.pause(); // new token: a pending autoplay retry must not start it again
  if (!r.hls && !r.pend) return playIn(i, T[i].ch);
  tryPlay(i);
}

// TV multiview: channel into tile i (pick mode, change channel); the sound tile keeps the route in step
export function zapTile(i, ch) {
  playIn(i, ch);
  if (i === P.active) setHash();
}

export function togglePlay() {
  if (R[P.active].nv) return NL.toggle(P.active);
  const v = R[P.active].video;
  if (!v) return;
  if (v.paused) tryPlay(P.active);
  else v.pause();
}
export function setMuted(m) {
  const v = R[P.active].video;
  if (!v) return;
  if (T[P.active].autoMuted) return unmuteAuto(); // chip/mute button after an autoplay mute
  v.muted = m;
}
export function setVolume(x) {
  const v = R[P.active].video;
  if (!v) return;
  if (T[P.active].autoMuted) T[P.active].autoMuted = false; // user picked a level: save it
  v.volume = x;
  if (x > 0 && v.muted) v.muted = false;
}

export const activeVideo = () => R[P.active].video;
export const activeHls = () => R[P.active].hls; // toolbox stream info
aoRegister(activeHls); // dev110: the audio-only toggle reaches the sound tile's hls.js

// Live window of the active tile for the seek bar: seekable range from the
// playlist, "live" = where hls.js normally sits (edge - 12 s).
function setDvr(r, on) {
  r.dvr = on;
  if (r.hls) r.hls.config.liveMaxLatencyDuration = on ? 1e6 : LIVE_MAX(r); // no snap back to live while rewound
}
function liveWin(r) {
  const v = r.video;
  const s = v?.seekable;
  if (!s?.length) return null;
  // hls.js keeps a finite media duration (seekable starts at 0), so take the
  // window from the playlist; native HLS reports it in seekable.
  const h = r.hls;
  const d = h && (h.levels[h.currentLevel] ?? h.levels[0])?.details;
  const f = d?.fragments;
  const start = f?.length ? f[0].start : s.start(0);
  const end = f?.length ? d.edge : s.end(s.length - 1);
  return { start, live: Math.max(start, Math.min(end, h?.liveSyncPosition ?? end - LIVE_SYNC(r))) };
}
export function liveState() {
  const r = R[P.active];
  if (r.nv) return NL.state(r.nv);
  const w = liveWin(r);
  if (!w) return null;
  const v = r.video;
  const cur = v.currentTime;
  if (r.dvr && cur >= w.live - 0.5 && !v.seeking) setDvr(r, false); // caught up (or hls.js jumped)
  return { start: w.start, live: w.live, cur, dvr: r.dvr };
}
// Any seek on a tile ('seeking' event: native controls bar, media keys, PiP window, the seek bar): behind the
// live point = rewound, so hls.js stops pulling it back to live; before the window = its oldest safe spot.
// Once per seek, never per frame. Native HLS (no hls.js) handles its own window.
function onSeek(i) {
  const r = R[i];
  if (!r.hls) return;
  const w = liveWin(r);
  if (!w) return;
  const a = seekAct(r.video.currentTime, w.start, w.live);
  if (a.dvr !== r.dvr) setDvr(r, a.dvr);
  if (a.to != null) r.video.currentTime = a.to;
}
export function goLive() {
  const r = R[P.active];
  if (r.nv) return NL.live(r.nv);
  const v = r.video;
  setDvr(r, false);
  const st = liveState();
  if (v && st) v.currentTime = st.live;
}
export function seekLive(t) {
  const r = R[P.active];
  if (r.nv) return NL.seek(r.nv, t);
  const st = liveState();
  if (!st) return;
  const to = liveTarget(t, st.start, st.live);
  if (to == null) return goLive();
  setDvr(r, true);
  r.video.currentTime = to;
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
  return { min: 160, max: Math.max(160, Math.round((innerHeight / zoom()) * 0.6)) };
}
export function setDockH(h, persist = true) {
  if (h == null) P.dockH = null;
  else {
    const { min, max } = dockLimits();
    P.dockH = Math.round(Math.min(max, Math.max(min, h)));
  }
  if (persist) save('zapp.dockH', P.dockH);
}

// Back from TV sleep / a long hidden spell (wake.js): a tile the system paused meanwhile starts fresh (the server
// has dropped the idle channel); one that claims to play but does not move in 3 s is restarted too. A pause the
// user made before leaving stays. One document listener, nothing while visible.
let hiddenAt = 0,
  woke = 0;
function wake(at) {
  if (!at || P.off || Date.now() - woke < 5000) return; // APK zappwake + visibilitychange: once
  const away = Date.now() - at;
  if (away >= WAKE_MS) woke = Date.now();
  T.forEach((tile, i) => {
    const r = R[i],
      v = r.nv || r.video,
      ch = tile.ch;
    if (!ch || !v) return;
    if (r.cool && tile.error) return void playIn(i, ch); // held by the server while hidden: fresh start now
    const act = wakeAct(away, v.paused, r.wasPaused ? r.pausedAt : 0, at, WAKE_MS, !!r.nv?.gone);
    if (act === 'restart') return playIn(i, ch, true);
    if (act !== 'check') return;
    const t0 = v.currentTime,
      tok = r.token;
    setTimeout(() => {
      if (r.token === tok && tile.ch === ch && !v.paused && v.currentTime === t0) playIn(i, ch, true);
    }, 3000);
  });
}
if (typeof document !== 'undefined') {
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) return void ((hiddenAt = Date.now()), bgOn());
    bgOff();
    const at = hiddenAt;
    hiddenAt = 0;
    wake(at);
  });
  // APK 0.3.3+: onResume after 30 s+ away (detail: ms away), for WebViews that keep the page "visible"
  addEventListener('zappwake', (e) => +e.detail > 0 && wake(Date.now() - e.detail));
}

// Background audio (web, hidden tab): the sound tile keeps playing on purpose. Chrome throttles a hidden page's
// timers to once a minute after a few silent minutes, so a stall there never recovered (hls.js polled the playlist
// once a minute, fetched no segment). A Worker ticks while hidden (its timers are not throttled, its messages run
// here): a sound tile that should play but has not moved for a while is rebuilt (wake.js bgAct); a fresh hls.js
// chains its loads on network callbacks. Nothing runs while visible; the worker exists only while hidden.
let bgw = null;
function bgOn() {
  if (bgw || TV || typeof Worker === 'undefined' || !T.some((t, i) => t.ch && R[i].hls)) return;
  try {
    const url = URL.createObjectURL(new Blob([`setInterval(()=>postMessage(0),${BG_TICK})`], { type: 'text/javascript' }));
    bgw = new Worker(url);
    URL.revokeObjectURL(url);
    bgw.onmessage = bgTick;
  } catch {
    bgw = null;
  }
}
function bgOff() {
  if (!bgw) return;
  bgw.terminate();
  bgw = null;
  R.forEach((r) => (r.bg.movedAt = 0));
}
function bgTick() {
  if (!document.hidden) return bgOff();
  const now = Date.now();
  T.forEach((tile, i) => {
    const r = R[i],
      v = r.video,
      ch = tile.ch;
    const on = !!(ch && v && r.hls && i === P.active && !v.muted && !v.paused && !r.wasPaused && !tile.error && !P.off);
    if (bgAct(r.bg, now, v?.currentTime, on) === 'rebuild') {
      console.warn('live', `tile ${i + 1}`, 'background stall: rebuilding');
      playIn(i, ch, true);
    }
  });
}
