// Pure helpers of the player toolbox (Toolbox.svelte): stream info rows, buffer ahead, rate text.
export const SPEEDS = [0.5, 0.75, 1, 1.25, 1.5, 2]; // dev93: 0.5x added (pitch kept: Toolbox sets preservesPitch)
export const SLEEPS = [0, 15, 30, 60, 90];

/** Seconds buffered ahead of t in a TimeRanges-like {length, start(i), end(i)}. */
export function ahead(b, t) {
  if (!b) return 0;
  for (let i = 0; i < b.length; i++) if (b.start(i) <= t + 0.25 && t < b.end(i)) return Math.max(0, b.end(i) - t);
  return 0;
}

/** bit/s -> "4.2 Mb/s" / "640 kb/s"; empty for nothing. kbps: the value is in kb/s already. */
export function rate(x, kbps = false) {
  const b = +x * (kbps ? 1000 : 1);
  if (!(b > 0)) return '';
  return b >= 1e6 ? `${(b / 1e6).toFixed(1)} Mb/s` : `${Math.round(b / 1e3)} kb/s`;
}

const up = (s) => (s ? String(s).toUpperCase() : '');

/**
 * Info rows [label key, text] from what is known: el = {w, h, dropped, total, buf}, hls = {bitrate, vcodec,
 * acodec} or null, live = server stats (whitelisted Dispatcharr status) or null, vod = probe info or null,
 * src = source name.
 */
export function infoRows({ el = {}, hls = null, live = null, vod = null, src = '' }) {
  const rows = [];
  const add = (k, v) => v && rows.push([k, String(v)]);
  add('src', src || live?.m3u_profile_name || '');
  add('stream', live?.stream_name);
  const vc = up(live?.video_codec || vod?.video?.codec || hls?.vcodec);
  add('video', [vc, live?.source_fps && `${Math.round(live.source_fps)} fps`].filter(Boolean).join(' · '));
  const res = el.w ? `${el.w}×${el.h}` : live?.resolution || (vod?.video?.width && `${vod.video.width}×${vod.video.height}`);
  add('res', res);
  const ac = up(live?.audio_codec || vod?.audio?.codec || hls?.acodec);
  const ach = live?.audio_channels || (vod?.audio?.channels && `${vod.audio.channels}ch`);
  const out = live?.audio_out === 'aac' ? '→ AAC' : '';
  add('audio', [ac, ach, out].filter(Boolean).join(' '));
  add('bitrate', rate(live?.source_bitrate, true) || rate(live?.avg_bitrate, true) || rate(hls?.bitrate) || rate(vod?.bitrate));
  add('buffer', el.buf != null && `${el.buf.toFixed(1)} s`);
  if (el.total > 0) add('dropped', `${el.dropped} / ${el.total}`);
  return rows;
}
