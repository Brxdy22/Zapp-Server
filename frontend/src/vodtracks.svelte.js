// Audio / subtitle choice of one VOD title (VodPlayer). info.tracks comes from the server probe:
// audio = every audio stream (`a=<i>` on /play picks it; ffmpeg maps 0:a:i), subs = subtitle streams;
// text ones are written by the HLS job as WebVTT (subfeed.js). Direct play has neither, so a non-default
// audio track or subtitles on switch the title to remux.
import { S, setSetting } from './settings.svelte.js';
import { pickAudio, pickSub, prefOf, norm } from './tracks.js';

export class VodTracks {
  aud = $state(0); // index into audio list
  sub = $state(-1); // index into subs list (text tracks only), -1 = off
  audio = $state.raw([]);
  subs = $state.raw([]);
  #ready = false;
  #stop = null;
  #video = null;

  constructor(base) {
    this.base = base;
  }

  /** Once per title: lists from the probe, starting picks from the Settings prefs. */
  init(info) {
    if (this.#ready) return;
    this.#ready = true;
    this.audio = info?.tracks?.audio || [];
    this.subs = (info?.tracks?.subs || []).filter((s) => s.text).slice(0, 8); // server writes the first 8 text tracks
    this.aud = pickAudio(this.audio, S.audioLang);
    this.sub = pickSub(this.subs, S.subLang);
  }

  /** Another source (provider) was picked: its probe has its own track lists, pick again from prefs. */
  reset() {
    this.detach();
    this.#ready = false;
  }

  get has() {
    return this.audio.length > 1 || this.subs.length > 0;
  }
  /** Mode to play: direct cannot pick audio or carry subtitles. */
  mode(use) {
    return use === 'direct' && (this.aud > 0 || this.sub >= 0) ? 'remux' : use;
  }
  /** Extra /play query. */
  q() {
    const a = this.audio[this.aud]?.i ?? 0;
    return a ? `&a=${a}` : '';
  }

  /** After a start: feed the picked subtitles (HLS modes only). */
  async attach(video, used) {
    this.detach();
    this.#video = video;
    if (this.sub < 0 || used === 'direct' || !video) return;
    const s = this.subs[this.sub];
    const { subsOn } = await import('./subfeed.js');
    if (this.#video !== video || this.subs[this.sub] !== s) return;
    this.#stop = subsOn(video, this.base, s.i);
  }
  detach() {
    this.#stop?.();
    this.#stop = null;
  }

  /** Track menu controller. restart() replays the title at the same spot (VodPlayer.pickMode). */
  ctl(restart, used) {
    return {
      live: false,
      load: async () => ({
        audio: this.audio.map((a, k) => ({ id: k, lang: a.lang, title: a.title, extra: [a.codec?.toUpperCase(), a.channels && `${a.channels}ch`].filter(Boolean).join(' ') })),
        audioCur: this.aud,
        subs: this.subs.map((s, k) => ({ id: k, lang: s.lang, title: s.title, forced: s.forced })),
        subCur: this.sub,
      }),
      pickAudio: (k) => {
        if (k === this.aud) return;
        this.aud = k;
        const l = norm(this.audio[k]?.lang);
        if (l) setSetting('audioLang', l);
        restart();
      },
      pickSub: (k) => {
        if (k === this.sub) return;
        const was = this.sub;
        this.sub = k;
        setSetting('subLang', prefOf(k < 0 ? null : this.subs[k]));
        if (k >= 0 && used() === 'direct') return restart(); // no job to read subtitles from: remux
        if (was >= 0 || k >= 0) this.attach(this.#video, used());
      },
    };
  }
}
