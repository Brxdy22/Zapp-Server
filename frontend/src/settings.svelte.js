// Settings tab values (Player, Layout/UI), shared by every browser: saved copy on the server
// (/api/settings, SQLite), working copy in localStorage for an instant first paint. The server GET runs
// after first paint (idle) and never blocks playback; a change applies at once and is PUT in the background.

import { ACCENTS } from './c3-core.js';
import { who } from './session.js';
import { isAdmin } from './access.js';

const KEY = 'zapp.settings';
export const DEFAULTS = { maxTiles: 4, liveLatency: 'normal', skipStep: 10, autoNext: true, guideWide: false, accent: '', theme: 'dark',
  // Track language prefs (tracks.js): '' = stream default / subtitles off
  audioLang: '', subLang: '',
  // dev126 (F9 S4): subtitle look (substyle.js; TV app native subtitles from npVer 8): size s|m|l|xl, box behind
  subSize: 'm', subBg: true,
  // Title page trailers (dev82): web on, TV opt-in; kid profiles never (Title.svelte)
  trailers: true, trailersTv: false };
const LANG = /^[a-z]{2,3}$/;
const OK = {
  audioLang: (v) => v === '' || (typeof v === 'string' && LANG.test(v)),
  subLang: (v) => v === '' || v === 'on' || (typeof v === 'string' && LANG.test(v)),
  subSize: (v) => ['s', 'm', 'l', 'xl'].includes(v),
  subBg: (v) => typeof v === 'boolean',
  maxTiles: (v) => [1, 2, 4].includes(v),
  liveLatency: (v) => ['low', 'normal', 'safe'].includes(v),
  skipStep: (v) => [10, 15, 20, 30].includes(v),
  autoNext: (v) => typeof v === 'boolean',
  guideWide: (v) => typeof v === 'boolean',
  accent: (v) => ACCENTS.includes(v),
  theme: (v) => v === 'dark' || v === 'light',
  trailers: (v) => typeof v === 'boolean',
  trailersTv: (v) => typeof v === 'boolean',
};
// hls.js live numbers per latency preset: sync = seconds behind the newest segment, max = jump back past it
export const LATENCY = { low: { sync: 8, max: 14 }, normal: { sync: 12, max: 20 }, safe: { sync: 18, max: 30 } };

const pick = (o) => {
  const out = {};
  if (o && typeof o === 'object') for (const k in OK) if (OK[k](o[k])) out[k] = o[k];
  return out;
};
const readLS = (k) => {
  try {
    return localStorage.getItem(k);
  } catch {
    return null;
  }
};
let cached = null;
try {
  cached = JSON.parse(readLS(KEY) || 'null');
} catch {}
// Before the Settings tab these lived in their own keys: carried over once (and to the server below)
const legacy = () => {
  const o = {};
  const step = Number(readLS('zapp.skipStep'));
  if (OK.skipStep(step)) o.skipStep = step;
  const a = readLS('zapp.autoNext');
  if (a === '0' || a === '1') o.autoNext = a === '1';
  const w = readLS('zapp.guideWide');
  if (w === '0' || w === '1') o.guideWide = w === '1';
  return o;
};
const local = cached ? pick(cached) : legacy();

export const S = $state({ ...DEFAULTS, ...local });
// UI signals (not stored): bumped by the Settings tab, watched by the players
export const UI = $state({ floatReset: 0 });

// dev136: keys the viewer picked (Settings tab here, or saved on the server), so a pick equal to the default still
// counts as a pick (the settings cache always holds every key, so it cannot tell). Read by the live player
// (livelat.js: music channels default to the 'safe' delay only when liveLatency was never picked).
const PICKED = 'zapp.picked';
const picked = new Set();
try {
  const a = JSON.parse(readLS(PICKED) || '[]');
  if (Array.isArray(a)) for (const k of a) if (k in OK) picked.add(k);
} catch {}
function markPicked(k) {
  if (picked.has(k)) return;
  picked.add(k);
  try {
    localStorage.setItem(PICKED, JSON.stringify([...picked]));
  } catch {}
}
/** The viewer chose this setting (a value other than the default, or the default picked on purpose). */
export const isPicked = (k) => picked.has(k) || S[k] !== DEFAULTS[k];

function cache() {
  try {
    localStorage.setItem(KEY, JSON.stringify(pick(S)));
  } catch {}
}

let pending = {};
const touched = new Set(); // changed in this page load: newer than any server answer in flight
let timer = 0;
function flush() {
  timer = 0;
  const body = pending;
  pending = {};
  if (!Object.keys(body).length || !isAdmin(who)) return; // non-admin: prefs stay in this browser (server: 403)
  fetch('/api/settings', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
    keepalive: true,
  }).catch(() => {});
}
addEventListener('pagehide', () => timer && (clearTimeout(timer), flush()));

export function setSetting(k, v) {
  if (!OK[k]?.(v)) return;
  markPicked(k);
  if (S[k] === v) return;
  S[k] = v;
  cache();
  touched.add(k);
  pending[k] = v;
  clearTimeout(timer);
  timer = setTimeout(flush, 300); // a burst of clicks = one PUT
}

// Server copy, once per page load, off the first-paint path. Server wins for keys it has saved;
// keys only this browser has (first visit after upgrade) are pushed up. A signed-in non-admin keeps own prefs
// in this browser only (shared copy fills gaps once, nothing is PUT: the server answers 403).
const idle = globalThis.requestIdleCallback || ((f) => setTimeout(f, 200));
idle(
  () =>
    Promise.resolve(globalThis.__zappAuth) // login state first (main.js sets `who` from the same answer)
      .then(() => fetch('/api/settings'))
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => {
        if (!d) return;
        const srv = pick(d.settings);
        const saved = new Set(Array.isArray(d.saved) ? d.saved : []);
        const up = {};
        const own = !isAdmin(who); // non-admin: this browser's own prefs win, the shared copy only fills gaps
        for (const k in OK) {
          if (own) {
            if (saved.has(k) && !touched.has(k) && !(k in local) && S[k] !== srv[k]) S[k] = srv[k];
          } else if (saved.has(k)) {
            if (touched.has(k)) continue; // a change made meanwhile is newer
            if (S[k] !== srv[k]) S[k] = srv[k];
          } else if (k in local && S[k] !== DEFAULTS[k]) up[k] = S[k];
          if (saved.has(k) && S[k] === srv[k]) markPicked(k); // a saved choice in use counts as picked
        }
        cache();
        if (Object.keys(up).length) {
          Object.assign(pending, up);
          if (!timer) timer = setTimeout(flush, 300);
        }
      })
      .catch(() => {}),
  { timeout: 2000 }
);
