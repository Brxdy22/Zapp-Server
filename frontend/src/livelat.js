// dev136: live delay for music / audio-only channels (pure, livelat136.test.js). Their provider goes silent for
// 10-15 s at times, more than the normal ~12 s buffer: when the viewer never picked a live delay, an audio-only
// channel sits at the 'safe' preset (18 s behind, jump at 30 s). A pick in Settings always wins; other channels as
// before. Only the live-edge distance changes: the start point is still set by the cold start logic (player).

/** Preset key: the viewer's pick, else 'safe' on an audio-only channel, else the setting (= the default). */
export const latKey = (pref, picked, audio) => (picked || !audio ? pref : 'safe');

/** { sync, max } for one start, from the preset table (settings LATENCY). */
export const latFor = (table, pref, picked, audio) => table[latKey(pref, picked, audio)] ?? table.normal;

/** hls.js BUFFER_CODECS data: sound only (no video / muxed track). */
export const codecsAudioOnly = (d) => !!d && !!d.audio && !d.video && !d.audiovideo;

/** hls.js levels at MANIFEST_PARSED: every level says audio codec only (needs CODECS in the playlist; often absent). */
export const levelsAudioOnly = (levels) =>
  Array.isArray(levels) && levels.length > 0 && levels.every((l) => l && !!l.audioCodec && !l.videoCodec && !l.width && !l.height);
