// dev119 (F9 S3a): native Media3 engine of the Android TV app (APK 0.8.0+ with window.ZappApp.np), web side.
// Lazy chunk: VodPlayer imports it only on a TV whose app has the np bridge and ZappApp.npEnabled() (the per-device
// "Player: Native (beta)" setting; the gate is inlined there, so a web browser never downloads a byte of this file).
// NativeVideo is a small <video>-like facade (currentTime, duration, paused, ended, seeking, seekable, buffered,
// error, play(), pause(), events) so VodPlayer keeps its handlers. The app plays on its own SurfaceView under the
// transparent page (html.np). Bridge = wiki zapp-f9-media3-plan "S3a bridge contract (final)":
//   web -> app: ZappApp.np(JSON {cmd, ...}) -> JSON {ok} | {ok:false, err}; app -> web: window.zappNP.ev(JSON {ev, id, ...}).
// The app sends state changes at once and the position only every 500 ms while playing (at = its Date.now()); the
// clock between two position messages is interpolated (pos + (now - at) * rate): no per-frame bridge call, no rAF.
import { holdAwake } from './tvawake.js';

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

/** Native or web for this start. S3a: the server's plan says ok, full screen movie / episode, nothing the native
 * engine cannot do yet (subtitles, night preset, A/V delay, audio only = web engine until S3b-S5). */
export function useNative({ info, full = true, sub = -1, night = 'off', av = 0, ao = false } = {}) {
  return !!(info?.native?.ok === true && full && sub < 0 && (!night || night === 'off') && !(+av > 0) && !ao);
}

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
  'html.np .app,html.np .vp.full video{visibility:hidden}';
let styled = false;
let live = null; // the facade the app's events go to (one native player at a time)
let seq = 0; // play session id (open.id; every event echoes it, older ones are dropped)

const range = (s, e) => ({ length: e > s ? 1 : 0, start: () => s, end: () => e });
const num = (x) => (typeof x === 'number' && isFinite(x) ? x : null);

export class NativeVideo extends EventTarget {
  #app;
  #now;
  #wall;
  #doc;
  #c = null; // last clock {pos, dur, at, rate, run, ss, se} (ms)
  #open = null; // last open command (a reopen after the app stopped on its own)
  #gone = false; // the app stopped native play by itself (Home, sleep): play() opens again at the spot
  #first = false;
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
  mode = null; // the app's mode event {fps, hdr, audio, vcodec, acodec} (toolbox line: S3b)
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

  /** Open a server path (never a URL or token: the app adds its own device token for its own https origin).
   * fmt: 'file' (direct) | 'hls' (remux / transcode). Returns false when the app refused (error event fired). */
  open({ path, kind = 'movie', fmt = 'hls', startMs = 0, title = '' }) {
    if (typeof path !== 'string' || !path.startsWith('/api/') || /\/\/|[\s\\#]/.test(path)) throw new Error('np: path only');
    live = this;
    this.id = ++seq;
    this.#first = false;
    this.#gone = false;
    this.paused = true;
    this.ended = false;
    this.seeking = false;
    this.error = null;
    this.readyState = 0;
    const st = Math.max(0, Math.round(startMs));
    this.#c = { pos: st, dur: 0, at: this.#now(), rate: 1, run: false, ss: 0, se: 0 };
    this.#open = { path, kind, fmt, startMs: st, live: false, latency: null, audio: null, text: null, title: String(title || '').slice(0, 200), id: this.id };
    const d = this.#doc;
    if (d) {
      if (!styled && d.head) {
        const s = d.createElement('style');
        s.textContent = STYLE;
        d.head.appendChild(s);
        styled = true;
      }
      d.documentElement.classList.add('np');
    }
    return this.#send('open', this.#open);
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
        this.mode = { fps: e.fps, hdr: e.hdr, audio: e.audio, vcodec: e.vcodec, acodec: e.acodec };
        return;
      case 'stopped':
        // the app ended native play by itself: 'app' (Home, sleep) = paused here, play() opens again at the spot;
        // 'off' (setting switched to Web) = an error the player answers with the web engine
        c.pos = this.#raw();
        c.run = false;
        if (e.why === 'off') return this.#fail({ code: 'disabled', first: !this.#first });
        this.#gone = true;
        this.#doc?.documentElement.classList.remove('np'); // the app made the page opaque again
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
    const p = this.#raw() / 1000; // the app sends no buffer level (S3a): the toolbox shows 0 ahead
    return range(p, p);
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
      this.#doc?.documentElement.classList.add('np');
      this.#send('open', this.#open);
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
    this.paused = true;
    this.#awake(false);
    this.#doc?.documentElement.classList.remove('np');
  }
}
