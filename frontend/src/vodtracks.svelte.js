// Audio / subtitle choice of one VOD title (VodPlayer). info.tracks comes from the server probe:
// audio = every audio stream (`a=<i>` on /play picks it; ffmpeg maps 0:a:i), subs = subtitle streams;
// text ones are written by the HLS job as WebVTT (subfeed.js). Direct play has neither, so a non-default
// audio track or subtitles on switch the title to remux.
// Start pick (dev54, startSub): the viewer's own pick for this title (this session, per profile) wins, then
// the Settings subtitle pref, then a FORCED track (foreign parts only) in the UI / audio language, else off.
// dev114 (F6): online subtitles (info.osubs, server cache) follow the embedded ones as {online: id, lang, title,
// hi}: one whole WebVTT file each (subfeed.subsFile), no job needed, so direct play keeps playing direct. The
// server remembers this profile's online pick per title (info.osubs.pick; PUT .../osubs/pick on change).
// dev120 (F9 S3b): native direct play (TV app npVer 2, native(f, 2, true)): no remux for audio / subtitles: the
// app switches its own tracks (f.pick, Exo index = probe position, or Exo's list when they do not map:
// nativeplay.syncTracks sets xa / xt), bitmap subtitles listed too; online ones stay page-drawn (subfeed.js).
import { S, setSetting } from './settings.svelte.js';
import { pickAudio, startSub, isForced, prefOf, norm, sameLang } from './tracks.js';
import { locale, need } from './i18n.svelte.js';
import { pid } from './profiles.svelte.js';

// Subtitle picks per title this session: `${profile}:${title base}` -> 'off' | {lang, forced, title, i}.
// sessionStorage: kept over a page reload (TV app), gone with the session. Max 200 titles.
const MEMO = 'zapp.subpick';
let memo = null;
function memoGet() {
  if (memo) return memo;
  try {
    memo = new Map(Object.entries(JSON.parse(sessionStorage.getItem(MEMO) || '{}')));
  } catch {
    memo = new Map();
  }
  return memo;
}
function memoSet(key, v) {
  const m = memoGet();
  m.delete(key);
  m.set(key, v);
  while (m.size > 200) m.delete(m.keys().next().value);
  try {
    sessionStorage.setItem(MEMO, JSON.stringify(Object.fromEntries(m)));
  } catch {}
}

const online = (o) => ({ online: o.id, lang: o.lang, title: o.name, hi: !!o.hi, text: true });

export class VodTracks {
  aud = $state(0); // index into audio list
  sub = $state(-1); // index into subs list (text tracks only), -1 = off
  audio = $state.raw([]);
  subs = $state.raw([]);
  #ready = false;
  #stop = null;
  #video = null;
  search = false; // dev114: online search allowed (key set, not a kid profile)
  #opick = null; // server's remembered online pick (id) of this profile
  #all = []; // every probe subtitle (native direct lists bitmap ones too)
  #txt = []; // the text ones the server writes (web engine / remux)
  #aud0 = [];
  nd = false; // native direct with track switching (npVer 2)
  np = null; // its facade (pick)
  np1 = false; // native on an APK without track switching: a subtitle pick goes back to start() (web engine)
  xa = false; // audio menu = Exo's list (did not map)
  xt = false;

  constructor(base, vid = '') {
    this.base = base;
    this.vid = vid; // player viewer id (?v=): its own server session
    this.key = `${pid}:${base}`;
  }

  /** Once per title: lists from the probe, starting picks from the Settings prefs. */
  init(info) {
    if (this.#ready) return;
    this.#ready = true;
    this.audio = this.#aud0 = info?.tracks?.audio || [];
    this.#all = (info?.tracks?.subs || []).map((s) => (!s.forced && isForced(s) ? { ...s, forced: true } : s)); // "English (Forced)" titles too
    const own = (this.#txt = this.#all.filter((s) => s.text).slice(0, 8)); // server writes the first 8 text tracks
    const os = info?.osubs;
    this.search = !!os?.search;
    this.#opick = os?.pick || null;
    this.subs = [...own, ...(os?.list || []).map(online)];
    this.aud = pickAudio(this.audio, S.audioLang);
    const manual = memoGet().get(this.key) ?? null;
    const on = manual?.online ? this.subs.findIndex((s) => s.online === manual.online) : -1;
    const remembered = !manual && this.#opick ? this.subs.findIndex((s) => s.online === this.#opick) : -1;
    this.sub =
      on >= 0
        ? on
        : remembered >= 0
          ? remembered
          : startSub(own, {
              pref: S.subLang,
              audioLang: this.audio[this.aud]?.lang,
              uiLang: locale(),
              manual: manual?.online ? null : manual,
            });
  }

  /** dev114: a just downloaded online subtitle ({id, lang, name, hi}): added (once) and picked. */
  addOnline(sub, restart, used) {
    let k = this.subs.findIndex((s) => s.online === sub.id);
    if (k < 0) {
      this.subs = [...this.subs, online(sub)];
      k = this.subs.length - 1;
    }
    this.#opick = sub.id; // the server already saved it as this profile's pick
    this.ctl(restart, used).pickSub(k, true);
  }

  /** Another source (provider) was picked: its probe has its own track lists, pick again from prefs. */
  reset() {
    this.detach();
    this.#ready = false;
  }

  /** dev120: engine of this play: f = native facade (null = web), ver = npVer, direct = native plan direct. */
  native(f = null, ver = 0, direct = false) {
    this.np = f && ver >= 2 && direct ? f : null;
    this.np1 = !!f && ver < 2;
    const nd = !!this.np;
    if (nd === this.nd && !this.xa && !this.xt) return;
    const a = this.audio[this.aud];
    const s = this.subs[this.sub];
    const on = this.subs.filter((x) => x.online);
    this.nd = nd;
    this.xa = this.xt = false;
    this.audio = this.#aud0;
    this.aud = Math.max(0, a?.x ? this.audio.findIndex((t) => sameLang(t.lang, a.lang)) : this.audio.indexOf(a));
    this.subs = [...(nd ? this.#all : this.#txt), ...on];
    this.sub = !s ? -1 : s.x ? this.subs.findIndex((t) => !t.online && sameLang(t.lang, s.lang)) : this.subs.indexOf(s);
  }
  /** open.audio / open.text (Exo index; null = default audio / text off): native direct only. */
  npOpen() {
    const s = this.subs[this.sub];
    return this.nd ? { audio: this.audio[this.aud]?.i ?? null, text: s && !s.online ? s.i : null } : { audio: null, text: null };
  }

  /** Mode to play: direct cannot pick audio or carry subtitles (the web engine). */
  mode(use) {
    if (this.nd) return use;
    return use === 'direct' && (this.aud > 0 || (this.sub >= 0 && !this.subs[this.sub]?.online)) ? 'remux' : use;
  }
  /** Extra /play query. */
  q() {
    if (this.nd) return '';
    const a = this.audio[this.aud]?.i ?? 0;
    return a ? `&a=${a}` : '';
  }

  /** After a start: feed the picked subtitles (HLS modes only). */
  async attach(video, used) {
    this.detach();
    this.#video = video;
    const s = this.subs[this.sub];
    if (!s || (used === 'direct' && !s.online) || !video) return;
    const { subsOn, subsFile } = await import('./subfeed.js');
    if (this.#video !== video || this.subs[this.sub] !== s) return;
    this.#stop = s.online ? subsFile(video, `${this.base}/osubs/${s.online}.vtt`) : subsOn(video, this.base, s.i, this.vid);
  }
  detach() {
    this.#stop?.();
    this.#stop = null;
  }

  /** Track menu controller. restart() replays the title at the same spot (VodPlayer.pickMode). */
  ctl(restart, used) {
    return {
      live: false,
      load: async () => ((this.search || this.subs.some((s) => s.online)) && (await need('osubs')), {
        audio: this.audio.map((a, k) => ({ id: k, lang: a.lang, title: a.title, extra: [a.codec?.toUpperCase(), a.channels && `${a.channels}ch`].filter(Boolean).join(' ') })),
        audioCur: this.aud,
        subs: this.subs.map((s, k) => ({ id: k, lang: s.lang, title: s.title, forced: s.forced, online: !!s.online, hi: s.hi })),
        subCur: this.sub,
        search: this.search,
      }),
      pickAudio: (k) => {
        if (k === this.aud) return;
        this.aud = k;
        const l = norm(this.audio[k]?.lang);
        if (l) setSetting('audioLang', l);
        if (this.nd) return this.np.pick('audio', this.audio[k]?.i ?? k); // local switch in the app
        restart();
      },
      pickSub: (k, saved = false) => {
        if (k === this.sub) return;
        const was = this.sub;
        this.sub = k;
        const s = k < 0 ? null : this.subs[k];
        memoSet(this.key, s ? (s.online ? { online: s.online } : { lang: s.lang, forced: !!s.forced, title: s.title || '', i: s.i }) : 'off');
        // a forced track is this title's own default, not a "subtitles on" pref for every title
        if (!s?.forced && !s?.online) setSetting('subLang', prefOf(s));
        const op = s?.online || null; // dev114: the server's per-title online pick follows (only when it changes)
        if (!saved && op !== this.#opick && this.base.startsWith('/api/vod/')) {
          this.#opick = op;
          fetch(`${this.base}/osubs/pick`, {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ id: op }),
          }).catch(() => {});
        }
        if (this.np1 && k >= 0) return restart(); // APK without track switching: start() picks the web engine
        if (this.nd) this.np.pick('text', s && !s.online ? s.i : null); // the app draws embedded ones
        else if (k >= 0 && !s.online && used() === 'direct') return restart(); // no job to read subtitles from: remux
        if (was >= 0 || k >= 0) this.attach(this.#video, used());
      },
    };
  }
}
