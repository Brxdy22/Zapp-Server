// Track menu controller for the live player (active tile). Lazy: part of the track menu chunk.
// Audio: the channel job's tracks from the server (TS PMT); a pick restarts the channel with `a=<n>`.
// Subtitles: the text tracks the player exposes (captions need the full hls.js build: picking
// "Closed captions" turns them on for this channel session and restarts the tile with it). Live starts
// with them off on every channel (livesubs.js); a pick here never changes the Settings pref (VOD's).
import { P, T, retry, activeVideo, hlsFull } from './player.svelte.js';
import { pickedAudio } from './livetracks.js';
import { setSetting } from './settings.svelte.js';
import { norm } from './tracks.js';
import { liveCc, setLiveSub } from './livesubs.js';
import { textList, applyText } from './livetext.js';

// TS stream_type -> short codec name
const CODEC = { 3: 'MP2', 4: 'MP2', 6: 'AC3', 15: 'AAC', 17: 'AAC', 129: 'AC3', 135: 'E-AC3', 138: 'DTS' };

export function liveCtl() {
  return {
    live: true,
    async load() {
      const ch = T[P.active].ch;
      if (!ch) return null;
      let d = null;
      try {
        const r = await fetch(`/api/live/${ch.id}/tracks`, { cache: 'no-store' });
        d = r.ok ? await r.json() : null;
      } catch {}
      const v = activeVideo();
      const tt = textList(v);
      return {
        audio: (d?.tracks || []).map((a, k) => ({ id: k, lang: a.lang, extra: CODEC[a.type] || '' })),
        audioCur: d?.audio ?? 0,
        subs: tt.map((x, k) => ({ id: k, lang: x.language, title: x.label })),
        subCur: tt.findIndex((x) => x.mode === 'showing'),
        // no tracks yet: offer captions when the build in use cannot show them, or report none found
        cc: !tt.length ? (liveCc(ch.id) && hlsFull() ? 'none' : 'offer') : '',
      };
    },
    pickAudio(k, track) {
      const ch = T[P.active].ch;
      if (!ch) return;
      pickedAudio.set(ch.id, k);
      const l = norm(track?.lang);
      if (l) setSetting('audioLang', l);
      retry(P.active); // new job with that track
    },
    pickSub(k) {
      const v = activeVideo();
      const ch = T[P.active].ch;
      if (k === 'cc') {
        setLiveSub(ch?.id, 'on');
        return retry(P.active); // reload with the captions-capable build, caption parsing on
      }
      setLiveSub(ch?.id, k < 0 ? -1 : k); // this channel session only
      applyText(v, k < 0 ? -1 : k);
    },
  };
}
