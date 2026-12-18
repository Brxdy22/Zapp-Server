// dev119: native Media3 engine of the Android TV app (APK 0.8.0+ with window.ZappApp.np), web side.
// Lazy chunk: VodPlayer imports it only on a TV whose app has the np bridge and ZappApp.npEnabled() (the per-device
// "Player: Native (beta)" setting; the gate is inlined there, so a web browser never downloads a byte of this file).
// NativeVideo is a small <video>-like facade (currentTime, duration, paused, ended, seeking, seekable, buffered,
// error, play(), pause(), events) so VodPlayer keeps its handlers. The app plays on its own SurfaceView under the
// transparent page (html.np). Bridge contract:
//   web -> app: ZappApp.np(JSON {cmd, ...}) -> JSON {ok} | {ok:false, err}; app -> web: window.zappNP.ev(JSON {ev, id, ...}).
// The app sends state changes at once and the position only every 500 ms while playing (at = its Date.now()); the
// clock between two position messages is interpolated (pos + (now - at) * rate): no per-frame bridge call, no rAF.
// dev120 (APK 0.8.1 = ZappApp.npVer() 2): subtitles / audio switch / audio only
// on native: embedded tracks by Exo index (open.audio/text, audio{i}, text{i}; probe order mapped by mapTracks, else
// Exo's own list), sidecar / online WebVTT drawn here in a DOM overlay (SubLayer: one setTimeout to the next cue
// boundary, re-armed by the app's events), buffer level from pos.buf, mode{dec,adec}, open.rep (app's final report).
// dev122 (APK 0.8.3 = npVer 4): night mode + A/V delay run in the app
// (Media3 AudioProcessor on PCM): open.night/avdelay + live night{preset}/avdelay{ms}; mode.fx '' | pcm | na.
// dev123 (APK 0.8.4 = npVer 5): frame-rate match in the app: open.fps (server probe)
// + mode.afr (off | sys | nofps | none | keep:<hz> | switched:<hz> | failed | '') for the toolbox.
// dev124 (APK 0.8.5 = npVer 6): mode.hout = what the TV really shows
// (dv | hdr10 | hlg | sdr | tonemap | '' unknown) for the toolbox HDR row; nothing sent to the app.
// dev125 (APK 0.9.0 = npVer 7): live too (livenative.js): open.live / latency /
// latencyMax, pos.edge (the live point in the window, -1 on VOD) and goLive() = {cmd:'live'}.
// dev143 (APK npVer 9 = livegate.js NP_RECT): the app moves / resizes its picture without stopping it:
// {cmd:'rect', x, y, w, h, vw, vh} = draw into that box (screen CSS px of a vw x vh viewport, rounded outwards);
// {cmd:'rect', x:0, y:0, w:0, h:0} = the whole screen again (w / h <= 0); the app keeps it across opens, a stop clears it. view() sends it; the page then shows (html.npm)
// with a hole over the box (a fixed element outside the zoomed <body>, the page colour as its huge shadow).
// 1.2.1-dev1 (APK 1.5 = npVer 10): open.pt / open.afr from the server TV config (cfgNative), open.sub styled by the
// app, cmd warm (tvcfg.js npWarm), and stats.zap; the first stats with ff >= 0 goes to ffmetric.js once per open.
import { holdAwake } from './tvawake.js';
import { presetOf } from './nightcore.js';
import { clampAv } from './avoffset.js';
import { norm, sameLang } from './tracks.js';
import { MODES as SHAPES } from './aspect.js';
import { ffSend } from './ffmetric.js';

// ---------- engine choice (pure, nativeplay119.test.js) ----------
/** The cap string from ZappApp.caps() (only `cap` goes to the server), '' when missing / bad. */
export function capOf(app) {
  try {
    const c = JSON.parse(app.caps()).cap;
    return typeof c === 'string' && /^[a-z0-9:;,]{1,512}$/.test(c) ? c : '';
  } catch {
    return '';
  }
}

/** Cap for /info: '' = web engine. The app keeps the 3-failures-in-24 h rule itself (npEnabled() turns false). */
export function npCap(app = globalThis.window?.ZappApp) {
  return app && typeof app.np === 'function' ? capOf(app) : '';
}

/** dev121: the app's stats event -> {n, ms, ff, cls} (bad numbers -> 0 / -1), or null when nothing usable. */
export function statsOf(e) {
  const n = num(e?.n), ms = num(e?.ms), ff = num(e?.ff);
  if (n == null && ms == null && ff == null) return null;
  return { n: n > 0 ? Math.round(n) : 0, ms: ms > 0 ? Math.round(ms) : 0, ff: ff >= 0 ? Math.round(ff) : -1, cls: e.cls === 'hi' || e.cls === 'lo' ? e.cls : '' };
}

/** Bridge version: ZappApp.npVer() (APK 0.8.1 = 2); missing / bad = 1 (APK 0.8.0: audio / text stubs). */
export function npVer(app = globalThis.window?.ZappApp) {
  try {
    const v = app?.npVer?.();
    return Number.isInteger(v) && v > 1 ? v : 1;
  } catch {
    return 1;
  }
}

/** Why this start stays on the web engine ('' = native): full (not full screen), plan (server plan not ok), night,
 * av (A/V delay on an APK without npVer 4; dev122: 4+ plays them natively), sub / ao (subtitle / audio only on an APK
 * without npVer 2 = npVer 1 rule). */
export function engineWhy({ info, full = true, sub = -1, night = 'off', av = 0, ao = false, ver = 1 } = {}) {
  if (!full) return 'full';
  if (info?.native?.ok !== true) return 'plan';
  if (ver < 4 && night && night !== 'off') return 'night';
  if (ver < 4 && +av > 0) return 'av';
  if (ver < 2 && sub >= 0) return 'sub';
  if (ver < 2 && ao) return 'ao';
  return '';
}
export const useNative = (o) => !engineWhy(o);
/** npVer 4: night mode + A/V delay run in the app. */
export const fxNative = (ver) => ver >= 4;
/** npVer 5: the app matches the TV refresh rate to open.fps. */
export const afrNative = (ver) => ver >= 5;
/** Caption style: open.sub {size, bg} goes to npVer 8+ apps. npVer 10 (APK 1.5, NpSub) styles its SubtitleView from
 * it (size s|m|l|xl, box or outline); npVer 8 / 9 take the field and ignore it (their default look). */
export const subNative = (ver) => ver >= 8;
/** 1.2.1-dev1: npVer 10 (APK 1.5): open.pt (passthrough auto | off) / open.afr (off | vod | all) from the server's TV
 * config (tvcfg.js ptAfr) win over the app's cache and local prefs; and `cmd warm` (tvcfg.js npWarm). Older apps:
 * neither field, no command. */
export const cfgNative = (ver) => ver >= 10;
const PT = ['auto', 'off'];
const AFR = ['off', 'vod', 'all'];
/** dev132: npVer 8 (APK 0.9.4): the app draws the picture shape itself (open.aspect + cmd aspect {m}, VOD + live).
 * Older apps answer an unknown command with an error: they never get either. */
export const aspNative = (ver) => ver >= 8;
/** Picture shape id for the app: aspect.js MODES, anything else fit. */
export const aspOf = (m) => (SHAPES.includes(m) ? m : 'fit');
/** open.sub: {size: s|m|l|xl, bg: bool} from Settings > Player (bad values: m / true). */
export const subOf = (o) => ({ size: ['s', 'm', 'l', 'xl'].includes(o?.size) ? o.size : 'm', bg: o?.bg !== false });
/** open.fps: probe frame rate 1 < fps <= 200, 3 decimals; else null (the app then reads the stream). */
/** dev143: the box rect (getBoundingClientRect, rect px) -> {x, y, w, h, vw, vh} in screen CSS px for cmd rect
 * (k = tv.js rectScale(); x / y floored, right / bottom ceiled: the picture never shows a seam inside the page's
 * hole), clamped to the vw x vh viewport; null = no usable box (hidden, zero size). */
export function boxOf(r, k = 1, vw = 0, vh = 0) {
  if (!r || !(r.width > 0) || !(r.height > 0) || !(k > 0)) return null;
  const W = vw > 0 ? Math.round(vw) : Infinity, H = vh > 0 ? Math.round(vh) : Infinity;
  const x = Math.max(0, Math.floor(r.left * k)), y = Math.max(0, Math.floor(r.top * k));
  const x2 = Math.min(W, Math.ceil((r.left + r.width) * k)), y2 = Math.min(H, Math.ceil((r.top + r.height) * k));
  if (!(x2 > x) || !(y2 > y)) return null;
  return { x, y, w: x2 - x, h: y2 - y, vw: W === Infinity ? 0 : W, vh: H === Infinity ? 0 : H };
}
const boxKey = (b) => (b ? `${b.x},${b.y},${b.w},${b.h},${b.vw},${b.vh}` : 'full');

export const fpsOf = (f) => (Number.isFinite(+f) && f !== null && +f > 1 && +f <= 200 ? Math.round(+f * 1000) / 1000 : null);

// ---------- track mapping (pure) ----------
const langOk = (a, b) => !norm(a) || !norm(b) || norm(a) === norm(b);
const same = (p, x) => Array.isArray(p) && Array.isArray(x) && p.length === x.length && p.every((t, k) => langOk(t?.lang, x[k]?.lang));
/** Server probe (tracks.audio / tracks.subs, ffmpeg order) vs the app's tracks event (Exo order) per type: true =
 * same count and every pair's language compatible ('' / und = any), so probe position k = Exo index k. */
export const mapTracks = (probe, exo) => ({ audio: same(probe?.audio || [], exo?.audio), text: same(probe?.subs || [], exo?.text) });

const like = (list, t) => {
  if (!t) return -1;
  const k = list.findIndex((x) => sameLang(x.lang, t.lang) && !!x.forced === !!t.forced);
  return k >= 0 ? k : list.findIndex((x) => sameLang(x.lang, t.lang));
};
const codecOf = (m) => String(m || '').split('/')[1]?.split(/[;.]/)[0] || '';

/** Native direct (tr.nd): after the app's tracks event, keep the menus and the app's selection in line. A type that
 * does not map switches its menu to Exo's own list for this play (entry i = Exo index, x = true); then the wanted
 * index is sent when the app shows another one (f.pick sends each value once). */
export function syncTracks(tr, f, probe, exo) {
  if (!exo || !Array.isArray(exo.audio) || !Array.isArray(exo.text)) return;
  const m = mapTracks(probe, exo);
  if (!m.audio || tr.xa) {
    const cur = tr.audio[tr.aud];
    const list = [];
    exo.audio.forEach((a, i) => a?.ok !== false && list.push({ i, lang: a.lang || '', title: a.label || '', codec: codecOf(a.mime), channels: a.ch > 0 ? a.ch : 0, x: true }));
    let k = tr.xa ? list.findIndex((a) => a.i === cur?.i) : -1;
    if (k < 0) k = like(list, cur);
    if (k < 0) k = list.findIndex((a) => exo.audio[a.i].sel);
    tr.xa = true;
    tr.audio = list;
    tr.aud = Math.max(0, k);
  }
  if (!m.text || tr.xt) {
    const cur = tr.subs[tr.sub];
    const list = [];
    exo.text.forEach((t, i) => t?.ok !== false && list.push({ i, lang: t.lang || '', title: t.label || '', forced: !!t.forced, text: true, x: true }));
    let k = -1;
    if (cur && !cur.online) {
      if (tr.xt) k = list.findIndex((t) => t.i === cur.i);
      if (k < 0) k = like(list, cur);
      if (k < 0 && !tr.xt) k = list.findIndex((t) => exo.text[t.i].sel);
    }
    tr.xt = true;
    tr.subs = [...list, ...tr.subs.filter((s) => s.online)];
    tr.sub = cur?.online ? tr.subs.indexOf(cur) : k;
  }
  const a = tr.audio[tr.aud];
  if (a && exo.audio[a.i] && !exo.audio[a.i].sel) f.pick('audio', a.i);
  const s = tr.subs[tr.sub];
  const want = s && !s.online && exo.text[s.i] ? s.i : null;
  const sel = exo.text.findIndex((t) => t?.sel);
  if ((sel < 0 ? null : sel) !== want) f.pick('text', want);
}

// ---------- sidecar subtitles (pure part) ----------
const ENT = { amp: '&', lt: '<', gt: '>', nbsp: '\u00a0' };
const plain = (x) => String(x || '').replace(/<[^>]*>/g, '').replace(/&(amp|lt|gt|nbsp);/g, (_, k) => ENT[k]);
/** Cues ({startTime, endTime, text}, s) at time t: the text shown and the next boundary (s, Infinity = none). */
export function cueAt(cues, t) {
  let text = '';
  let next = Infinity;
  for (const c of cues) {
    if (c.startTime <= t && t < c.endTime) {
      text += (text ? '\n' : '') + plain(c.text);
      if (c.endTime < next) next = c.endTime;
    } else if (c.startTime > t && c.startTime < next) next = c.startTime;
  }
  return { text, next };
}
/** ms until the next boundary at clock rate (a little late so the boundary has passed), -1 = no timer. */
export const cueWait = (next, t, rate = 1) => (next < Infinity ? Math.max(20, Math.ceil(((next - t) * 1000) / (rate || 1)) + 15) : -1);

/** open.fmt from the played mode: direct = the Range file proxy, remux / transcode = an HLS playlist. */
export const fmtOf = (mode) => (mode === 'direct' ? 'file' : 'hls');

// ---------- clock (pure) ----------
/** Interpolated position (s) from the last position message: pos/at in ms, at = local time the pos was read. */
export function clockAt(c, now) {
  if (!c) return 0;
  let p = c.pos;
  if (c.run) p += Math.max(0, now - c.at) * (c.rate || 1);
  if (c.dur > 0) p = Math.min(p, c.dur);
  return Math.max(0, p) / 1000;
}

// ---------- facade ----------
const STYLE =
  'html.np,html.np body,html.np .vp.full,html.np .vp.full .stage{background:transparent!important}' +
  'html.np .app,html.np .vp.full video{visibility:hidden}' +
  '.npsub{position:absolute;left:4%;right:4%;bottom:7%;text-align:center;pointer-events:none;white-space:pre-line;line-height:1.3;font-size:5vh}' +
  'html.npm,html.npm body{background:transparent!important}' +
  '.nphole{position:fixed;z-index:-1;pointer-events:none;display:none;box-shadow:0 0 0 200vmax var(--bg,#0f1114)}html.npm .nphole{display:block}' +
  '.npsub span{background:rgba(0,0,0,.6);color:#fff;padding:0 .3em;-webkit-box-decoration-break:clone;box-decoration-break:clone}';
let styled = false;
let live = null; // the facade the app's events go to (one native player at a time)
let seq = 0; // play session id (open.id; every event echoes it, older ones are dropped)

const range = (s, e) => ({ length: e > s ? 1 : 0, start: () => s, end: () => e });
const num = (x) => (typeof x === 'number' && isFinite(x) ? x : null);

/** TextTrack stand-in on the facade (subfeed.js adds its cues here): draws the cue text in one div over the
 * transparent page at the facade's clock. One setTimeout to the next cue boundary while playing, re-armed by the
 * app's events (pos / seeked / paused / playing ...) and cue changes (one microtask per batch); nothing else runs. */
class SubLayer {
  cues = [];
  #m = 'disabled';
  #f;
  #doc;
  #el = null;
  #t = 0;
  #q = false;
  #txt = '';
  constructor(f, doc) {
    this.#f = f;
    this.#doc = doc;
  }
  get mode() {
    return this.#m;
  }
  set mode(m) {
    this.#m = m;
    this.redo();
  }
  addCue(c) {
    this.cues.push(c);
    this.later();
  }
  removeCue(c) {
    const k = this.cues.lastIndexOf(c);
    if (k >= 0) this.cues.splice(k, 1);
    this.later();
  }
  later() {
    if (this.#q) return;
    this.#q = true;
    queueMicrotask(() => ((this.#q = false), this.redo()));
  }
  redo() {
    clearTimeout(this.#t);
    this.#t = 0;
    const f = this.#f;
    if (this.#m !== 'showing' || !this.cues.length || f.gone) return this.#show('');
    const t = f.currentTime;
    const { text, next } = cueAt(this.cues, t);
    this.#show(text);
    const w = f.running ? cueWait(next, t, f.rate) : -1;
    if (w >= 0) this.#t = setTimeout(() => this.redo(), w);
  }
  #show(txt) {
    if (txt === this.#txt) return;
    this.#txt = txt;
    const d = this.#doc;
    if (!this.#el && txt && d) {
      const v = d.querySelector('.vp.full .stage video');
      const e = (this.#el = d.createElement('div'));
      e.className = 'npsub';
      e.appendChild(d.createElement('span'));
      if (v) v.after(e);
      else d.body.appendChild(e);
    }
    if (!this.#el) return;
    this.#el.firstChild.textContent = txt;
    this.#el.style.display = txt ? '' : 'none';
  }
  kill() {
    clearTimeout(this.#t);
    this.#t = 0;
    this.#m = 'disabled';
    this.#el?.remove();
    this.#el = null;
    this.#txt = '';
  }
}

export class NativeVideo extends EventTarget {
  #app;
  #now;
  #wall;
  #doc;
  #c = null; // last clock {pos, dur, at, rate, run, ss, se, buf, edge} (ms)
  #open = null; // last open command (a reopen after the app stopped on its own)
  #gone = false; // the app stopped native play by itself (Home, sleep): play() opens again at the spot
  #first = false;
  #ffm = false; // 1.2.1-dev1: this open's first-frame metric is out (ffmetric.js)
  #sub = null; // SubLayer (sidecar / online subtitles), made by subfeed.js through addTextTrack
  #box = null; // dev143: where the app draws (view()): null = full screen, else the cmd rect box
  #hole = null; // its exact screen px {l, t, w, h} (the page's hole)
  #vk = ''; // last rect sent (key)
  #rv = false; // view() used: this app takes rect (npVer 9)
  #holeEl = null;
  #last = {}; // last audio / text index asked of the app (open or pick): each value sent once
  #vo = false; // video off (audio only)
  id = 0;
  paused = true;
  ended = false;
  seeking = false;
  error = null;
  volume = 1; // the TV sets the volume (tvvol.js); kept for the shared code paths only
  muted = false;
  playbackRate = 1;
  readyState = 0;
  videoWidth = 0;
  videoHeight = 0;
  mode = null; // the app's mode event {fps, hdr, audio, vcodec, acodec, dec, adec, fx, afr, hout} (toolbox line)
  tracks = null; // the app's tracks event {audio, text} (npVer 2)
  stats = null; // dev121: the app's stats event {n, ms, ff, cls} (APK 0.8.2 = npVer 3; toolbox only)
  native = true;

  constructor(app = globalThis.window?.ZappApp, { now = () => performance.now(), wall = () => Date.now(), doc = globalThis.document, win = globalThis.window } = {}) {
    super();
    this.#app = app;
    this.#now = now;
    this.#wall = wall;
    this.#doc = doc;
    if (win) win.zappNP = { ev: (j) => live?.ev(j) }; // the app calls window.zappNP.ev(json)
  }

  // One command; a refused one ({ok:false, err}) or a broken bridge is an error event (code = err).
  #send(cmd, extra) {
    let r;
    try {
      r = this.#app.np(JSON.stringify({ cmd, ...extra }));
      r = typeof r === 'string' ? JSON.parse(r) : r;
    } catch (e) {
      r = { ok: false, err: 'bridge' };
    }
    if (r?.ok === false) {
      this.#fail({ code: r.err || 'bridge', first: !this.#first });
      return false;
    }
    return true;
  }
  #fire(t) {
    this.dispatchEvent(new Event(t));
  }
  #fail(err) {
    if (this.#c) this.#c.run = false;
    this.paused = true;
    this.error = { code: 'unknown', http: 0, body: '', first: false, off: false, name: '', ...err };
    this.#awake(false);
    this.#fire('error');
  }
  #awake(on) {
    try {
      holdAwake('np', on); // the page's keep-awake sees no playing <video> while native plays
    } catch {}
  }
  #raw() {
    return clockAt(this.#c, this.#now()) * 1000;
  }
  get running() {
    return !!this.#c?.run;
  }
  get rate() {
    return this.#c?.rate || 1;
  }
  get gone() {
    return !this.#c || this.#gone;
  }
  /** subfeed.js: the facade's one subtitle layer (sidecar / online WebVTT drawn by the page). */
  addTextTrack() {
    return (this.#sub ??= new SubLayer(this, this.#doc));
  }
  /** npVer 2: Exo audio / text index (text null = off), sent only when it changes. */
  pick(type, i) {
    if (this.#last[type] === i) return;
    this.#last[type] = i;
    if (this.#open) this.#open[type] = i; // a reopen (after the app stopped) keeps it
    if (this.#c && !this.#gone) this.#send(type, { i });
  }
  /** npVer 4: night preset / A/V delay (ms, audio later) live in the app; sent only when it changes. */
  night(p) {
    this.#fx('night', 'preset', presetOf(p));
  }
  avDelay(ms) {
    this.#fx('avdelay', 'ms', clampAv(ms));
  }
  /** dev132 (npVer 8): picture shape (aspect.js mode id); only when the open carried one, sent only when it changes. */
  aspect(m) {
    if (!this.#open || this.#open.aspect === undefined) return;
    m = aspOf(m);
    if (this.#open.aspect === m) return;
    this.#open.aspect = m; // a reopen (after the app stopped) keeps it
    if (this.#c && !this.#gone) this.#send('aspect', { m });
  }
  #fx(cmd, k, v) {
    if (!this.#open || this.#open[cmd] === undefined || this.#open[cmd] === v) return;
    this.#open[cmd] = v; // a reopen (after the app stopped) keeps it
    if (this.#c && !this.#gone) this.#send(cmd, { [k]: v });
  }
  /** npVer 2: audio only (video track off) or back. */
  videoOff(on) {
    on = !!on;
    if (on === this.#vo) return;
    this.#vo = on;
    if (this.#c && !this.#gone) this.#send('video', { off: on });
  }

  /** Open a server path (never a URL or token: the app adds its own device token for its own https origin).
   * fmt: 'file' (direct) | 'hls' (remux / transcode). Returns false when the app refused (error event fired). */
  open({ path, kind = 'movie', fmt = 'hls', startMs = 0, title = '', audio = null, text = null, rep = null, vOff = false, fx = null, fps, sub, aspect, pt, afr, live: lv = false, latency = null, latencyMax }) {
    if (typeof path !== 'string' || !path.startsWith('/api/') || /\/\/|[\s\\#]/.test(path)) throw new Error('np: path only');
    live = this;
    this.id = ++seq;
    this.#first = false;
    this.#ffm = false;
    this.#gone = false;
    this.paused = true;
    this.ended = false;
    this.seeking = false;
    this.error = null;
    this.readyState = 0;
    const st = Math.max(0, Math.round(startMs));
    this.#c = { pos: st, dur: 0, at: this.#now(), rate: 1, run: false, ss: 0, se: 0, buf: -1, edge: -1 };
    const ix = (i) => (Number.isInteger(i) && i >= 0 ? i : null);
    this.#last = { audio: ix(audio), text: ix(text) };
    this.#vo = !!vOff;
    this.tracks = null;
    this.stats = null;
    // open.rep: the app's own final resume report on onStop (movie / episode only)
    const r = rep && (rep.kind === 'movie' || rep.kind === 'episode') && Number.isSafeInteger(rep.id) && rep.id > 0
      ? { kind: rep.kind, id: rep.id, sid: Number.isSafeInteger(rep.sid) && rep.sid > 0 ? rep.sid : null } : null;
    this.#open = { path, kind, fmt, startMs: st, live: !!lv, latency: num(latency), ...this.#last, title: String(title || '').slice(0, 200), id: this.id, rep: r };
    // dev125: live only (npVer 7): Media3 maxOffsetMs (VOD open unchanged)
    if (latencyMax !== undefined) this.#open.latencyMax = num(latencyMax);
    // dev122: fx only for an app with npVer 4 (older apps: open unchanged, night / A/V never reach native there)
    if (fx) Object.assign(this.#open, { night: presetOf(fx.night), avdelay: clampAv(fx.av) });
    // dev123: fps only for an app with npVer 5 (caller passes undefined to older apps: open unchanged)
    if (fps !== undefined) this.#open.fps = fpsOf(fps);
    // dev126: caption style only for an app with npVer 8 (caller passes undefined to older apps: open unchanged)
    if (sub !== undefined) this.#open.sub = subOf(sub);
    // dev132: picture shape only for an app with npVer 8 (caller passes undefined to older apps: open unchanged)
    if (aspect !== undefined) this.#open.aspect = aspOf(aspect);
    // 1.2.1-dev1: server TV config for npVer 10 only (callers pass undefined to older apps: open unchanged); bad = left out
    if (PT.includes(pt)) this.#open.pt = pt;
    if (AFR.includes(afr)) this.#open.afr = afr;
    const d = this.#doc;
    if (d) {
      if (!styled && d.head) {
        const s = d.createElement('style');
        s.textContent = STYLE;
        d.head.appendChild(s);
        styled = true;
      }
      this.#cls(true);
    }
    return this.#reopen();
  }
  #reopen() {
    // dev143: the box (or full screen) first, then the open: the app keeps a rect across opens but a stop / its own
    // end clears it, so it is sent again with every open (one cheap call; the app opens straight into the box)
    if (this.#rv && !this.#rect(true)) return false;
    const ok = this.#send('open', this.#open);
    if (ok && this.#vo) this.#send('video', { off: true });
    return ok;
  }
  #rect(force = false) {
    const k = boxKey(this.#box);
    if (k === this.#vk && !force) return true;
    this.#vk = k;
    return this.#send('rect', this.#box ? { ...this.#box } : { x: 0, y: 0, w: 0, h: 0 });
  }
  /** html.np (full screen: the page transparent, hidden) or html.npm (box: the page shows, a hole over the box). */
  #cls(on) {
    const c = this.#doc?.documentElement?.classList;
    if (!c) return;
    const m = on && !!this.#box;
    if (on && !m) c.add('np');
    else c.remove('np');
    if (m) c.add('npm');
    else c.remove('npm');
    const h = this.#hole;
    if (m && h && this.#doc.createElement) {
      const e = (this.#holeEl ||= this.#doc.createElement('i'));
      if (e.style) e.style.cssText = `left:${h.l}px;top:${h.t}px;width:${h.w}px;height:${h.h}px;border-radius:${h.r}px`;
      if (e.className !== 'nphole') e.className = 'nphole';
      if (!e.isConnected) this.#doc.documentElement.appendChild?.(e); // outside the zoomed <body>: screen px
    }
  }
  /** dev143 (npVer 9): r = the video box (getBoundingClientRect) -> the app draws there and the page shows again with
   * a hole over it; r null = full screen again. k = rectScale, vw / vh = the viewport (screen CSS px). Nothing
   * stops or reopens; the rect goes out only when it changed (or with the next open). false = no usable box.
   * rad: the hole's corner radius (style px; the page colour covers the picture's corners: SurfaceView is square). */
  view(r, k = 1, vw = 0, vh = 0, rad = 0) {
    this.#rv = true;
    const b = r ? boxOf(r, k, vw, vh) : null;
    if (r && !b) return false;
    this.#box = b;
    this.#hole = r ? { l: r.left * k, t: r.top * k, w: r.width * k, h: r.height * k, r: Math.max(0, rad * k) } : null;
    if (!this.#c || this.#gone) return true; // goes with the next open / reopen
    this.#rect();
    this.#cls(true);
    return true;
  }
  /** The box the app draws into now (null = full screen). */
  get box() {
    return this.#box;
  }

  /** The app's event (JSON string; an object is accepted too). */
  ev(j) {
    let e = j;
    if (typeof j === 'string') {
      try {
        e = JSON.parse(j);
      } catch {
        return;
      }
    }
    if (!e || typeof e !== 'object' || live !== this || (e.id != null && e.id !== this.id)) return;
    const c = this.#c;
    if (!c) return;
    if (this.#sub && e.ev !== 'mode' && e.ev !== 'size' && e.ev !== 'tracks' && e.ev !== 'stats') this.#sub.later(); // after this event
    const d0 = c.dur;
    const dur = num(e.dur);
    if (dur != null && dur > 0) c.dur = dur; // -1 = unknown
    switch (e.ev) {
      case 'pos': {
        const p = num(e.pos);
        if (p != null && p >= 0) c.pos = p;
        if (num(e.rate) > 0) c.rate = e.rate;
        if (num(e.seekStart) != null) c.ss = e.seekStart;
        if (num(e.seekEnd) != null) c.se = e.seekEnd;
        if (num(e.buf) != null) c.buf = e.buf;
        if (num(e.edge) != null) c.edge = e.edge; // dev125: live point (window ms), -1 on VOD
        // anchor: the app read pos at its Date.now() `at` (same clock as this page's); a skewed / missing at = now
        const age = num(e.at) ? this.#wall() - e.at : 0;
        c.at = this.#now() - (age > 0 && age < 2000 ? age : 0);
        if (c.dur !== d0) this.#fire('durationchange');
        return this.#fire('timeupdate');
      }
      case 'ready':
        if (c.dur !== d0) this.#fire('durationchange');
        if (this.readyState < 1) {
          this.readyState = 1;
          this.#fire('loadedmetadata');
        }
        return;
      case 'playing':
        this.readyState = 4;
        c.run = true;
        c.at = this.#now();
        this.ended = false;
        this.seeking = false;
        if (this.paused) {
          this.paused = false;
          this.#fire('play');
        }
        this.#first = true;
        this.#awake(true);
        return this.#fire('playing');
      case 'paused':
        c.pos = this.#raw();
        c.run = false;
        if (this.paused) return;
        this.paused = true;
        this.#awake(false);
        return this.#fire('pause');
      case 'waiting':
        c.pos = this.#raw();
        c.run = false;
        return this.#fire('waiting');
      case 'seeked':
        this.seeking = false;
        return this.#fire('seeked');
      case 'ended':
        c.pos = c.dur || this.#raw();
        c.run = false;
        this.ended = true;
        this.#awake(false);
        if (!this.paused) {
          this.paused = true;
          this.#fire('pause');
        }
        return this.#fire('ended');
      case 'size':
        this.videoWidth = +e.w || 0;
        this.videoHeight = +e.h || 0;
        return;
      case 'mode':
        this.mode = { fps: e.fps, hdr: e.hdr, audio: e.audio, vcodec: e.vcodec, acodec: e.acodec, dec: e.dec, adec: e.adec, fx: e.fx || '', afr: typeof e.afr === 'string' ? e.afr : '', hout: typeof e.hout === 'string' ? e.hout : '' };
        return;
      case 'stats':
        // dev121: per-play stall metrics (toolbox row); no event fired, the toolbox reads it on its 2 s tick
        this.stats = statsOf(e);
        // 1.2.1-dev1: the first stats with a first frame -> one metric per open (fire-and-forget, paired TV only)
        if (!this.#ffm && this.stats?.ff >= 0) {
          this.#ffm = true;
          ffSend({ eng: 'native', kind: this.#open?.live ? 'live' : 'vod', ff: this.stats.ff, cls: this.stats.cls, zap: e.zap });
        }
        return;
      case 'tracks':
        this.tracks = { audio: Array.isArray(e.audio) ? e.audio : [], text: Array.isArray(e.text) ? e.text : [] };
        return this.#fire('tracks');
      case 'stopped':
        // the app ended native play by itself: 'app' (Home, sleep) = paused here, play() opens again at the spot;
        // 'off' (setting switched to Web) = an error the player answers with the web engine
        c.pos = this.#raw();
        c.run = false;
        if (e.why === 'off') return this.#fail({ code: 'disabled', first: !this.#first });
        this.#gone = true;
        this.#cls(false); // the app made the page opaque again
        if (this.paused) return;
        this.paused = true;
        this.#awake(false);
        return this.#fire('pause');
      case 'error':
        return this.#fail({
          code: typeof e.code === 'string' ? e.code : 'unknown',
          http: +e.http || 0,
          body: typeof e.body === 'string' ? e.body : '',
          first: e.first === true || !this.#first,
          off: e.off === true,
          name: typeof e.name === 'string' ? e.name : '',
        });
    }
  }

  /** Played a first frame since open. */
  get started() {
    return this.#first;
  }
  get currentTime() {
    return clockAt(this.#c, this.#now());
  }
  set currentTime(s) {
    const c = this.#c;
    if (!c || !isFinite(s)) return;
    const ms = Math.max(0, Math.round(s * 1000));
    c.pos = c.dur > 0 ? Math.min(ms, c.dur) : ms;
    c.at = this.#now();
    this.ended = false;
    if (this.#gone) return; // applied by the reopen
    this.seeking = true;
    this.#send('seek', { ms: c.pos });
    this.#sub?.later();
    this.#fire('seeking');
  }
  /** dev125 (npVer 7): the live point in the window (s), -1 = unknown / VOD. */
  get edge() {
    const e = this.#c?.edge;
    return e >= 0 ? e / 1000 : -1;
  }
  /** dev125 (npVer 7): back to the live point (the app's seekToDefaultPosition); seeked + pos follow like a seek. */
  goLive() {
    const c = this.#c;
    if (!c || this.#gone) return;
    if (c.edge >= 0) (c.pos = c.edge), (c.at = this.#now());
    this.seeking = true;
    this.#send('live');
    this.#fire('seeking');
  }
  get duration() {
    return this.#c?.dur > 0 ? this.#c.dur / 1000 : NaN;
  }
  get seekable() {
    const c = this.#c;
    return c ? range(c.ss / 1000, (c.se > 0 ? c.se : c.dur) / 1000) : range(0, 0);
  }
  get buffered() {
    const p = this.#raw() / 1000; // pos.buf = the app's bufferedPosition (APK 0.8.1; -1 / older: 0 ahead)
    return range(p, Math.max(p, (this.#c?.buf ?? -1) / 1000));
  }
  play() {
    const c = this.#c;
    if (!c) return Promise.resolve();
    if (this.ended) (c.pos = 0), (this.ended = false); // the app restarts an ended title from 0
    if (this.paused) {
      this.paused = false;
      this.#fire('play');
    }
    if (this.#gone) {
      this.#gone = false;
      this.#first = false;
      this.#open = { ...this.#open, startMs: Math.round(c.pos), id: (this.id = ++seq) };
      live = this;
      this.#cls(true);
      this.#reopen();
    } else this.#send('play');
    return Promise.resolve();
  }
  pause() {
    const c = this.#c;
    if (!c || this.paused) return;
    c.pos = this.#raw();
    c.run = false;
    this.paused = true;
    if (!this.#gone) this.#send('pause');
    this.#sub?.later();
    this.#awake(false);
    this.#fire('pause');
  }
  /** Stop + release the app's player; the page background comes back. Idempotent. */
  stop() {
    if (live === this) {
      live = null;
      try {
        this.#app.np(JSON.stringify({ cmd: 'stop' }));
      } catch {}
    }
    this.#c = null;
    this.#sub?.kill();
    this.paused = true;
    this.#awake(false);
    this.#cls(false);
  }
}
