// Live captions/subtitles: the text tracks the player itself exposes (hls.js full build: CEA-608/708
// captions of the stream; Safari native HLS: its in-band tracks). Lazy: loaded on the first `addtrack`
// of a live <video> or by the track menu, never on page load. Default off (livesubs.js).
import { S } from './settings.svelte.js';
import { liveTrack } from './tracks.js';

export const textList = (video) =>
  [...(video?.textTracks || [])].filter((tt) => (tt.kind === 'captions' || tt.kind === 'subtitles') && tt.label !== 'Zapp');

/** Show what the channel's choice says (want: -1 off, a track index, or 'on'), hide the others. */
export function applyText(video, want = -1) {
  const list = textList(video);
  const k = liveTrack(list.map((tt) => tt.language), want, S.subLang);
  list.forEach((tt, j) => {
    const m = j === k ? 'showing' : 'disabled';
    if (tt.mode !== m) tt.mode = m;
  });
}
