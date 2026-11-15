// UI strings. English is split at build time (vite.config.js zappEn, list in i18n-shell.js): the shell
// strings (nav, lock, Live tab, player, common) are in the main bundle; every other en.json section is a
// small lazy chunk, loaded with the page that uses it (lazy() below) or on the first t() miss. Every other
// ./locales/xx.json is one lazy chunk, fetched only when picked. t()/tp() are one Map.get on the plain path;
// the locale is $state so components re-render when it changes. Choice is per browser (localStorage
// zapp.lang). See docs/I18N.md.
import en, { parts } from 'virtual:zapp-en';
import { flat, tr, trp } from './i18n-core.js';

const BASE = flat(en); // English: shell now, each section merged in when its chunk lands
const files = import.meta.glob(['./locales/*.json', '!./locales/en.json']); // lazy: one chunk each
const LOAD = {};
for (const p in files) LOAD[p.slice(10, -5)] = files[p]; // './locales/xx.json' -> 'xx'

const cats = {}; // code -> flattened Map (loaded locales only)
const names = $state({ en: en._meta?.name || 'English' }); // _meta.name once a file is loaded
const rules = {};
const R = (c) => (rules[c] ||= new Intl.PluralRules(c));

// English sections: section -> promise (pending or done) / true once merged. ver bumps when one lands, so
// t() calls that missed (and only those: the hit path reads no extra state) render again.
const got = {};
const done = {};
let ver = $state(0);
const has = (s) => Object.hasOwn(parts, s);

function loadSec(s) {
  return (got[s] ||= parts[s]().then(
    (m) => {
      flat(m.default || m, s, BASE);
      done[s] = true;
      ver++;
    },
    () => void delete got[s], // offline / old deploy: the next miss retries (stale.js reloads on a gone chunk)
  ));
}

/** Load English sections ('dash', 'title'...). Never rejects. Unknown or shell-only names are skipped. */
export const need = (...secs) => Promise.all(secs.filter((s) => has(s) && !done[s]).map(loadSec));

/** A lazy component import plus the sections it shows: resolves to the module once both are in, so the
 *  page's first render already has its strings (no blank or raw-key flash). */
export const lazy = (p, ...secs) => Promise.all([p, need(...secs)]).then((r) => r[0]);

// Miss in every loaded catalogue. Section still to load -> '' for now (subscribes to ver, kicks the load);
// else undefined (really missing, the key shows).
function miss(key) {
  const i = key.indexOf('.');
  const s = i > 0 ? key.slice(0, i) : key;
  if (!has(s) || done[s]) return undefined;
  ver;
  loadSec(s);
  return '';
}

function displayName(c) {
  try {
    const n = new Intl.DisplayNames([c], { type: 'language' }).of(c);
    return n ? n[0].toLocaleUpperCase(c) + n.slice(1) : c;
  } catch {
    return c;
  }
}

let lc = $state('en');
let want = 'en';

/** Available languages: English + every locales/*.json. `name` is the file's _meta.name once loaded. */
export const locales = ['en', ...Object.keys(LOAD).sort()].map((code) => ({
  code,
  get name() {
    return names[code] || displayName(code);
  },
}));

export const locale = () => lc;

/** Load (if needed) then switch. Resolves true when switched; a newer call wins over a slower one. */
export async function setLocale(code) {
  if (code !== 'en' && !LOAD[code]) return false;
  want = code;
  if (code !== 'en' && !cats[code]) {
    try {
      const m = await LOAD[code]();
      const d = m.default || m;
      cats[code] = flat(d);
      if (d._meta?.name) names[code] = d._meta.name;
    } catch {
      return false;
    }
  }
  if (want !== code) return false;
  lc = code;
  try {
    localStorage.setItem('zapp.lang', code);
  } catch {}
  try {
    document.documentElement.lang = code;
  } catch {}
  return true;
}

export function t(key, vars) {
  const c = lc;
  return tr(c === 'en' ? null : cats[c], BASE, key, vars, miss);
}

export function tp(key, count, vars) {
  const c = lc;
  return trp(c === 'en' ? null : cats[c], BASE, R(c), R('en'), key, count, vars, miss);
}

// Startup: English shell at once (sync); a saved other language loads in the background and swaps in.
let saved = null;
try {
  saved = localStorage.getItem('zapp.lang');
} catch {}
if (saved && saved !== 'en' && LOAD[saved]) setLocale(saved);
