// Audio / subtitle tracks: pure helpers (no DOM, no Svelte), shared by the live and VOD players and
// Settings. Tested by `node --test frontend/src/tracks.test.js`.
//
// Language prefs (Settings, server-saved): audioLang '' = source default, else a 2/3 letter code;
// subLang '' = off, 'on' = first available, else a code. Codes from streams are ISO 639-2 (eng, ger,
// deu...), hls.js captions use 639-1 (en): both match through ISO below.

// ISO 639-1 -> 639-2 codes (B and T forms) for common languages
const ISO = {
  en: ['eng'], es: ['spa'], fr: ['fre', 'fra'], de: ['ger', 'deu'], it: ['ita'], pt: ['por'], nl: ['dut', 'nld'],
  sv: ['swe'], no: ['nor', 'nob', 'nno'], da: ['dan'], fi: ['fin'], is: ['ice', 'isl'], pl: ['pol'], cs: ['cze', 'ces'],
  sk: ['slo', 'slk'], sl: ['slv'], hr: ['hrv'], sr: ['srp'], bs: ['bos'], hu: ['hun'], ro: ['rum', 'ron'],
  bg: ['bul'], el: ['gre', 'ell'], tr: ['tur'], ru: ['rus'], uk: ['ukr'], et: ['est'], lv: ['lav'], lt: ['lit'],
  ar: ['ara'], he: ['heb'], fa: ['per', 'fas'], hi: ['hin'], ur: ['urd'], bn: ['ben'], ta: ['tam'], te: ['tel'],
  th: ['tha'], vi: ['vie'], id: ['ind'], ms: ['may', 'msa'], tl: ['tgl'], zh: ['chi', 'zho'], ja: ['jpn'],
  ko: ['kor'], ca: ['cat'], eu: ['baq', 'eus'], gl: ['glg'], ga: ['gle'], cy: ['wel', 'cym'], sq: ['alb', 'sqi'],
  mk: ['mac', 'mkd'], hy: ['arm', 'hye'], ka: ['geo', 'kat'], af: ['afr'], sw: ['swa'],
};
const TO1 = {};
for (const k in ISO) for (const c of ISO[k]) TO1[c] = k;

/** Short code for a stream language: 'eng' -> 'en', 'en-US' -> 'en', 'und'/'' -> ''. Unknown 3-letter codes stay. */
export function norm(code) {
  const c = String(code || '').toLowerCase().split(/[-_]/)[0];
  if (!c || c === 'und' || c === 'mis' || c === 'zxx' || c === 'mul') return '';
  return TO1[c] || c;
}
export const sameLang = (a, b) => !!norm(a) && norm(a) === norm(b);

/** Languages offered in Settings (639-1), in a stable order. */
export const LANGS = Object.keys(ISO);

const dn = {}; // ui language -> Intl.DisplayNames
/** Display name of a code in the UI language ('' when unknown). */
export function langName(code, ui = 'en') {
  const c = norm(code);
  if (!c) return '';
  try {
    const n = (dn[ui] ||= new Intl.DisplayNames([ui], { type: 'language' })).of(c);
    return n && n !== c ? n[0].toLocaleUpperCase(ui) + n.slice(1) : c.toUpperCase();
  } catch {
    return c.toUpperCase();
  }
}

const opts = {};
/** Settings choices: [{code, name}] sorted by name in the UI language. */
export const langOptions = (ui = 'en') =>
  (opts[ui] ||= LANGS.map((code) => ({ code, name: langName(code, ui) })).sort((x, y) => x.name.localeCompare(y.name, ui)));

/** Index (into list) of the audio track to start with: pref language, else the default flag, else 0. */
export function pickAudio(list, pref) {
  if (!list?.length) return 0;
  if (pref) {
    const k = list.findIndex((a) => sameLang(a.lang, pref));
    if (k >= 0) return k;
  }
  const d = list.findIndex((a) => a.default);
  return d >= 0 ? d : 0;
}

/** Index (into list) of the subtitle track to show, or -1 for off. Prefers a full track over a forced
 *  one of the same language. 'on' = the default-flagged or first track. */
export function pickSub(list, pref) {
  if (!pref || !list?.length) return -1;
  if (pref === 'on') {
    const d = list.findIndex((s) => s.default && !s.forced);
    return d >= 0 ? d : 0;
  }
  let forced = -1;
  for (let k = 0; k < list.length; k++) {
    if (!sameLang(list[k].lang, pref)) continue;
    if (!list[k].forced) return k;
    if (forced < 0) forced = k;
  }
  return forced;
}

// Forced subtitles: only the foreign-language parts (a sign, a line in another language). ffprobe flags
// them (disposition forced=1); many files only say so in the track title.
const FORCED = /\bforced\b|foreign\s+(?:parts?|language|dialog(?:ue)?)|\bparts?\s+only\b/i;
/** A forced track: the forced flag, or a title like "English (Forced)" / "Foreign parts only". */
export const isForced = (s) => !!s && (!!s.forced || FORCED.test(String(s.title || '')));

/** VOD default (dev54): index of the forced track to show when nothing else was asked for, else -1. Only
 *  forced tracks count; language: the viewer's UI language, else the audio track's, else an untagged one. */
export function pickForced(list, audioLang, uiLang) {
  if (!list?.length) return -1;
  const f = [];
  list.forEach((s, k) => isForced(s) && f.push(k));
  for (const want of [uiLang, audioLang]) {
    if (!norm(want)) continue;
    const k = f.find((j) => sameLang(list[j].lang, want));
    if (k !== undefined) return k;
  }
  const k = f.find((j) => !norm(list[j].lang));
  return k === undefined ? -1 : k;
}

/** Subtitle to start a VOD title with (index or -1 off). manual = the viewer's own pick for this title
 *  (null: none; 'off'; or the picked track {lang, forced, title, i}) wins; then the Settings pref (subLang);
 *  then a forced track (pickForced); else off. */
export function startSub(list, { pref = '', audioLang = '', uiLang = '', manual = null } = {}) {
  if (manual === 'off') return -1;
  if (manual && list?.length) {
    const same = (s) => norm(s.lang) === norm(manual.lang) && isForced(s) === !!manual.forced;
    let k = list.findIndex((s) => s.i === manual.i && same(s) && (s.title || '') === (manual.title || ''));
    if (k < 0) k = list.findIndex((s) => same(s) && (s.title || '') === (manual.title || ''));
    if (k < 0) k = list.findIndex(same);
    if (k >= 0) return k;
  }
  const k = pickSub(list, pref);
  return k >= 0 ? k : pickForced(list, audioLang, uiLang);
}

/** Live (livesubs.js): track index to show among the player's text tracks (langs: their languages), -1 =
 *  all off. want: -1 off, an index, or 'on' = the Settings language when one matches, else the first track. */
export function liveTrack(langs, want, pref = '') {
  if (want === 'on') {
    const list = (langs || []).map((lang) => ({ lang }));
    const k = pref && pref !== 'on' ? pickSub(list, pref) : -1;
    return k >= 0 ? k : list.length ? 0 : -1;
  }
  return typeof want === 'number' && want >= 0 && want < (langs || []).length ? want : -1;
}

/** Pref value to save when the user picks a track (subtitle Off = ''). */
export const prefOf = (track) => (track ? norm(track.lang) || 'on' : '');

/** Subtitle choices for a picker: Off first (id -1), then each track; on = the current one. Off is always
 *  there, so a title / source without subtitles still shows the choice (Toolbox, VOD). */
export const subChoices = (subs, cur) => [
  { id: -1, off: true, on: !(cur >= 0) },
  ...(subs || []).map((s, k) => ({ id: k, track: s, on: k === cur })),
];

/** Label of a track: title, else language name, else "Track N". Extra bits (codec, channels) by caller. */
export function label(track, ui = 'en') {
  const name = langName(track?.lang, ui);
  const title = (track?.title || '').trim();
  if (title && name && !title.toLowerCase().includes(name.toLowerCase())) return `${name} · ${title}`;
  return title || name || '';
}

// ---------- WebVTT (server sidecar: complete cue blocks, cue times on the video timeline) ----------
function secs(s) {
  const p = s.trim().split(':');
  let t = 0;
  for (const x of p) t = t * 60 + parseFloat(x.replace(',', '.'));
  return t;
}
const ARROW = /^\s*((?:\d+:)?\d{1,2}:\d{2}[.,]\d{1,3})\s+-->\s+((?:\d+:)?\d{1,2}:\d{2}[.,]\d{1,3})/;

/** Cues of a WebVTT text (whole file or a run of complete blocks): [{start, end, text}]. Header,
 *  NOTE/STYLE/REGION blocks and cue settings are skipped. Simple tags (<i>, <b>...) are kept: VTTCue
 *  renders them. */
export function parseVtt(txt) {
  const out = [];
  if (!txt) return out;
  const blocks = txt.replace(/\r\n?/g, '\n').split(/\n{2,}/);
  for (const b of blocks) {
    const lines = b.split('\n');
    let k = lines.findIndex((l) => l.includes('-->'));
    if (k < 0) continue;
    const m = ARROW.exec(lines[k]);
    if (!m) continue;
    const text = lines.slice(k + 1).join('\n').trim();
    if (!text) continue;
    const start = secs(m[1]);
    const end = secs(m[2]);
    if (!(end > start)) continue;
    out.push({ start, end, text });
  }
  return out;
}
