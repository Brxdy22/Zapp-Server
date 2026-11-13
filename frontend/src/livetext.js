// Live captions/subtitles: the text tracks the player itself exposes (hls.js full build: CEA-608/708
// captions of the stream; Safari native HLS: its in-band tracks). Lazy: loaded on the first `addtrack`
// of a live <video> or by the track menu, never on page load.
import { S } from './settings.svelte.js';
import { pickSub } from './tracks.js';

export const textList = (video) =>
  [...(video?.textTracks || [])].filter((tt) => (tt.kind === 'captions' || tt.kind === 'subtitles') && tt.label !== 'Zapp');

/** Show the track that matches the Settings subtitle pref (or track index k), hide the others. */
export function applyText(video, k) {
  const list = textList(video);
  if (k === undefined) k = pickSub(list.map((tt) => ({ lang: tt.language })), S.subLang);
  list.forEach((tt, j) => {
    const m = j === k ? 'showing' : 'disabled';
    if (tt.mode !== m) tt.mode = m;
  });
}
