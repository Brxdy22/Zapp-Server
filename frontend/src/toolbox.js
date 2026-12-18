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
export function infoRows({ el = {}, hls = null, live = null, vod = null, src = '', eng = '', np = null, st = '', afr = '', hdr = '' }) {
  const rows = [];
  const add = (k, v) => v && rows.push([k, String(v)]);
  add('eng', eng);
  if (np) {
    // dev120: the TV app's mode event (native player): what the TV really decodes / outputs
    add('npv', [np.fps > 0 && `${np.fps} fps`, np.hdr && up(np.hdr), np.vcodec, np.dec].filter(Boolean).join(' · '));
    add('npa', [np.audio, np.acodec, np.adec].filter(Boolean).join(' · '));
    add('afr', afr);
    add('hdr', hdr);
  } else add('hdr', hdr); // 1.1.2: web player: HDR title transcoded (hdr_tx from /info)
  add('st', st);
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

/** dev121: native stall metrics {n, ms, ff, cls} -> "2 stalls · 1.3 s stalled · first frame 812 ms · 60 s buffer" (t, tp = i18n). */
export function statText(s, t, tp) {
  if (!s) return '';
  return [
    tp('tools.st.n', s.n),
    t('tools.st.ms', { s: (s.ms / 1000).toFixed(1) }),
    s.ff >= 0 && t('tools.st.ff', { ms: s.ff }),
    s.cls && t(`tools.st.${s.cls}`),
  ].filter(Boolean).join(' · ');
}

/** dev123: the app's frame-rate match (mode.afr, npVer 5) -> "23.976 fps → 23.976 Hz" or why not ('' = unknown). */
export function afrText(np, t) {
  const a = np?.afr;
  if (!a) return '';
  const f = +np.fps > 0 ? `${+np.fps} fps` : '';
  const [k, hz = ''] = a.split(':');
  if (k === 'switched' || k === 'keep') return t(`tools.afr.${k}`, { f: f || '?', hz });
  const w = ['off', 'sys', 'nofps', 'none', 'failed'].includes(k) ? t(`tools.afr.${k}`) : a;
  return f && k !== 'nofps' ? `${f} · ${w}` : w;
}

/**
 * 1.1.2.1: web player HDR note: the server's hdr_tx (/info, any HDR title) only while the web player really plays
 * transcode (auto, a hand pick or a fallback); remux / direct keep the source HDR: no note. -> hdr_tx or null.
 */
export const webTx = (info, used) => (used === 'transcode' && info?.hdr_tx) || null;

const HDR_OK = new Set(['dv', 'hdr10', 'hlg', 'sdr', 'tonemap']);
/**
 * dev124: toolbox HDR row from the server plan (info.native: hdr_src, hdr_out = expected, hdr_warn) and the
 * app's mode (hdr = content, hout = what the TV really shows, APK 0.8.5). -> {text, warn} ('' = nothing to say:
 * SDR all the way). warn: the server transcode loses HDR / DV colours, or the TV does not show what was expected.
 */
export function hdrText(np, nat, t) {
  const src = String(nat?.hdr_src || np?.hdr || '');
  const exp = HDR_OK.has(nat?.hdr_out) ? nat.hdr_out : '';
  const act = HDR_OK.has(np?.hout) ? np.hout : '';
  const tv = act || exp;
  if (!src || ((src === 'sdr' || !/^(dv\d*|hdr10|hlg)$/.test(src)) && (!tv || tv === 'sdr'))) return { text: '', warn: '' };
  const m = /^dv(\d+)$/.exec(src);
  const name = m ? t('tools.hdr.dvp', { p: m[1] }) : t(`tools.hdr.src.${src}`);
  const out = tv ? t(`tools.hdr.out.${tv}`) + (act ? '' : ` ${t('tools.hdr.exp')}`) : '';
  let warn = '';
  const tm = nat?.hdr_warn === 'tonemapped' ? ` · ${t('tools.hdr.tm')}` : ''; // 1.1.2: server GPU tone-map (1.2.1: DV5 / DV10.0 too, libplacebo; dvcolors only when Vulkan fails)
  if (nat?.hdr_warn === 'washed' || nat?.hdr_warn === 'dvcolors') warn = t(`tools.hdr.warn.${nat.hdr_warn}`);
  else if (act && exp && act !== exp) warn = t('tools.hdr.warn.diff', { a: t(`tools.hdr.out.${act}`), e: t(`tools.hdr.out.${exp}`) });
  return { text: (out ? `${name} → ${out}` : name) + tm, warn };
}

/** dev120: engine line {n, why, arg} -> "Native player · direct" / "Web player · night mode" (t = i18n). */
export function engText(e, t) {
  if (!e) return '';
  const w = e.why ? t(`tools.eng.why.${e.why}`, { x: e.arg || '?' }) : e.arg;
  return t(e.n ? 'tools.eng.native' : 'tools.eng.web') + (w ? ` · ${w}` : '');
}
