// dev125: live full screen on the TV app's native Media3 player (APK 0.9.0 = ZappApp.npVer() 7). Lazy TV-only chunk: player.svelte.js imports it only after its gate
// (livegate.js natOk: TV, full screen, one tile, captions off, Native on, npVer 7), so a web browser never fetches it.
// The sound tile's <video> stays mounted and empty (hidden under html.np, the app draws under the transparent page);
// a NativeVideo facade (nativeplay.js) per tile drives the app: open per channel (zap = a new open on the warm
// player), the same v= viewer + s= start id as hls.js (the server's channel job is shared: no new upstream). Release
// stays web side (player.svelte.js release()). Rules (pure) in livenp.js.
import { NativeVideo, npVer, aspNative, cfgNative } from './nativeplay.js';
import { ptAfr } from './tvcfg.js';
import { aspectOf } from './aspect.js';
import { S, LATENCY } from './settings.svelte.js';
import { liveQuery } from './livetracks.js';
import { nightPref, avPref } from './nightpref.js';
import { AO, aoRegister } from './audioonly.svelte.js';
import { DV } from './dvr.svelte.js';
import { need } from './i18n.svelte.js';
import { liveTarget } from './liveseek.js';
import { liveOpen, natWin, errAct, reopen } from './livenp.js';
import { rectLive } from './livegate.js';
import { rectScale } from './tv.js';

let X = null; // player.svelte.js internals: { R, T, P, NWEB, vid, playIn, unslow, reasonText, STALL_MS }
const F = []; // facade per tile, made on its first native start and kept (warm: zaps and reopens reuse it)
const NF = []; // a native frame played on this channel session (errAct first rule)
const ENG = []; // engine errors after the first frame on this channel session (the 2nd -> web)
// the live player's box under the app's picture: transparent, its (empty) <video> hidden; nativeplay.js adds the rest
// dev143 (html.npm): the same for the dock / mini card box (the app draws into the box under the page's hole)
const STYLE =
  'html.np .player.tvfs,html.np .player.tvfs .tiles,html.np .player.tvfs .screen{background:transparent!important}html.np .player.tvfs video{visibility:hidden}' +
  'html.npm .player,html.npm .player .tiles,html.npm .player .screen{background:transparent!important}html.npm .player video{visibility:hidden}';
let styled = false;
let toastN = 0;

export function init(x) {
  X = x;
  // audio only (Toolbox toggle): the app's video track off / on (setAudioOnly calls every registered getter)
  aoRegister(() => (X.R.forEach((r) => r.nv?.videoOff(AO.on)), null));
}

function unstall(i) {
  const r = X.R[i];
  clearTimeout(r.stall);
  r.stall = 0;
  if (X.T[i].wait) X.T[i].wait = false;
}

function wire(i, f) {
  const { R, T, P } = X;
  const r = R[i];
  const on = (t, fn) => f.addEventListener(t, () => r.nv === f && fn());
  on('play', () => {
    if (i === P.active) P.paused = false;
  });
  on('playing', () => {
    r.played = NF[i] = true;
    r.tries = 0;
    unstall(i);
    X.unslow(i);
  });
  // stall chip: as the <video> listener (a real stall after a first native frame, never while paused)
  on('waiting', () => {
    if (r.stall || f.paused || !T[i].ch || !NF[i]) return;
    r.stall = setTimeout(() => {
      r.stall = 0;
      if (r.nv === f && !f.paused && T[i].ch && !T[i].error) T[i].wait = true;
    }, X.STALL_MS);
  });
  on('pause', () => {
    unstall(i);
    r.wasPaused = true; // also the app's stopped{app}: the wake path (player.svelte.js wake) restarts it
    r.pausedAt = Date.now();
    if (i === P.active) P.paused = true;
  });
  // after this event's dispatch (a refused open fires inside open())
  on('error', () => {
    const id = f.id;
    queueMicrotask(() => r.nv === f && f.id === id && fail(i, f));
  });
  f.eng = { n: 1, why: '', arg: 'live' }; // Toolbox "Player" row
  f.web = (w) => toWeb(i, w); // Toolbox "Use web player" (night / A/V not available with this audio)
  return f;
}

/** Tile i plays ch natively (player.svelte.js has reset the tile: prep). rebuild = retry / engine switch / wake. */
export function start(i, ch, rebuild) {
  const { R, T } = X;
  const r = R[i];
  if (!r.nv || !rebuild) (NF[i] = false), (ENG[i] = 0); // new channel session, or hls.js -> native
  const f = (F[i] ||= wire(i, new NativeVideo()));
  r.nv = f;
  unstall(i);
  const v = r.video;
  if (v.hasAttribute('src') || v.currentSrc) {
    v.removeAttribute('src'); // hls.js is gone (prep); the element's events are ignored while r.nv is set
    v.load();
  }
  const d = document;
  if (!styled && d.head) {
    const s = d.createElement('style');
    s.textContent = STYLE;
    d.head.appendChild(s);
    styled = true;
  }
  const ver = npVer();
  const o = liveOpen({ cid: ch.id, v: X.vid(i), s: r.sid, q: liveQuery(ch.id), lat: LATENCY[S.liveLatency] ?? LATENCY.normal, night: nightPref(), av: avPref(), ao: AO.on, title: ch.name || '', aspect: aspNative(ver) ? aspectOf(`ch:${ch.id}`) : undefined, ...ptAfr(cfgNative(ver)) });
  place(i); // dev143: the box (or full screen) goes with the open
  if (f.open(o)) f.play();
  T[i].blocked = false;
}

// ---------- dev143: native mini player (npVer 9 rect) ----------
// Out of full screen the app draws into the tile's video box (dock / TV mini card); the box is measured once per
// change (full screen in / out, dock <-> side spot, zap) and again only when it resizes (ResizeObserver on the
// <video>, window resize), debounced: no per-frame work, one layout read per settle.
let ro = null;
let roT = 0;
let roOn = -1; // tile watched (-1 none)
const later = () => {
  clearTimeout(roT);
  roT = setTimeout(() => roOn >= 0 && place(roOn), 120);
};
function watch(i) {
  if (roOn === i) return;
  unwatch();
  roOn = i;
  addEventListener('resize', later);
  if (typeof ResizeObserver === 'function') (ro = new ResizeObserver(later)).observe(X.R[i].video);
}
function unwatch() {
  if (roOn < 0) return;
  roOn = -1;
  clearTimeout(roT);
  removeEventListener('resize', later);
  ro?.disconnect();
  ro = null;
}

/** Tile i's native picture follows the page: full screen, or the box of its <video> (npVer 9 only). A box not laid
 * out yet (zero size) keeps the last one; the ResizeObserver brings the real one. */
export function place(i) {
  const { R, P } = X;
  const f = R[i]?.nv;
  if (!f || !rectLive(window.ZappApp)) return;
  if (P.full) {
    unwatch();
    return f.view(null);
  }
  const v = R[i].video;
  const r = v?.getBoundingClientRect();
  f.view(r, rectScale(), innerWidth, innerHeight, v?.closest?.('.tvmini') ? 9 : 6);
  watch(i);
}

/** Leave native on tile i (full screen left, multiview, captions, stop): the app stops; r.cur stays registered. */
export function off(i) {
  const r = X.R[i];
  const f = r.nv;
  if (!f) return;
  r.nv = null;
  unstall(i);
  if (roOn === i) unwatch();
  f.stop();
}

function fail(i, f) {
  const { R, T } = X;
  const r = R[i];
  const ch = T[i].ch;
  const e = f.error;
  if (!ch || !e) return;
  const a = errAct({ ...e, first: e.first && !NF[i] }, { tries: r.tries, eng: ENG[i] });
  if (a.act === 'web') return toWeb(i, a.why, e.code + (e.http ? ` ${e.http}` : ''));
  if (a.eng) ENG[i]++;
  const why = a.why;
  if (why?.reason === 'cooldown') r.cool = true;
  if (a.act === 'stop') {
    f.stop(); // the app has stopped already; the page is opaque again for the overlay
    unstall(i);
    T[i].error = X.reasonText(why) || `native ${e.code}${e.name ? `: ${e.name}` : ''}${e.http ? ` (HTTP ${e.http})` : ''}`;
    T[i].rec = why?.reason === 'recording' && Number.isInteger(why.rec) ? { id: why.rec, title: why.title || '' } : null;
    X.unslow(i);
    if (i === X.P.active) X.P.paused = true;
    return;
  }
  r.tries++;
  if (NF[i]) T[i].wait = true; // "Reconnecting..." while the reopen waits (cleared by its first frame)
  const id = f.id;
  setTimeout(() => r.nv === f && f.id === id && T[i].ch === ch && !T[i].error && X.playIn(i, ch, true), 1000 * r.tries);
}

// Native failed for this channel (before a first frame, twice after it, native off / refused): hls.js on the same
// tile with the same start id for the rest of the session; toast "Web player used" (as VOD).
function toWeb(i, why = 'err', arg = '') {
  const { R, T, NWEB } = X;
  const ch = T[i].ch;
  if (!ch || !R[i].nv) return;
  console.warn('live', `tile ${i + 1}`, 'native -> web player', why, arg);
  NWEB.add(ch.id);
  off(i);
  const n = ++toastN;
  need('vod').then(() => {
    if (n !== toastN) return;
    DV.msg = { key: 'vod.npWeb', vars: {}, np: n };
    setTimeout(() => DV.msg?.np === n && (DV.msg = null), 4000);
  });
  X.playIn(i, ch, true);
}

/** liveState() of a native tile: {start, live, cur, dvr} (s, window coordinates), null before the first pos. */
export function state(f) {
  const s = f.seekable;
  return s.length ? natWin(s.start(0), s.end(0), f.edge, f.currentTime) : null;
}
export function live(f) {
  f.goLive();
}
/** Seek bar / skip to t (s): liveseek.js rules (EDGE_PAD into the window, near the live point = go live). */
export function seek(f, t) {
  const w = state(f);
  if (!w) return;
  const to = liveTarget(t, w.start, w.live);
  if (to == null) return f.goLive();
  f.currentTime = to;
}

/** Play / pause of native tile i; play after a long pause (or after the app stopped by itself) = a fresh open. */
export function toggle(i) {
  const { R, T } = X;
  const r = R[i];
  const f = r.nv;
  const ch = T[i].ch;
  if (!f || !ch || T[i].error) return;
  if (!f.paused) return f.pause();
  if (reopen(f.gone, r.pausedAt, Date.now())) return X.playIn(i, ch, true);
  f.play();
}
