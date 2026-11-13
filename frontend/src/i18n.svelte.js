// UI strings. English is bundled (static import); every other ./locales/xx.json is its own lazy chunk,
// fetched only when picked. t()/tp() are one Map.get on the plain path; the locale is $state so
// components re-render when it changes. Choice is per browser (localStorage zapp.lang). See docs/I18N.md.
import en from './locales/en.json';
import { flat, tr, trp } from './i18n-core.js';

const BASE = flat(en);
const files = import.meta.glob(['./locales/*.json', '!./locales/en.json']); // lazy: one chunk each
const LOAD = {};
for (const p in files) LOAD[p.slice(10, -5)] = files[p]; // './locales/xx.json' -> 'xx'

const cats = {}; // code -> flattened Map (loaded locales only)
const names = $state({ en: en._meta?.name || 'English' }); // _meta.name once a file is loaded
const rules = {};
const R = (c) => (rules[c] ||= new Intl.PluralRules(c));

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
  return tr(c === 'en' ? null : cats[c], BASE, key, vars);
}

export function tp(key, count, vars) {
  const c = lc;
  return trp(c === 'en' ? null : cats[c], BASE, R(c), R('en'), key, count, vars);
}

// Startup: English at once (sync); a saved other language loads in the background and swaps in.
let saved = null;
try {
  saved = localStorage.getItem('zapp.lang');
} catch {}
if (saved && saved !== 'en' && LOAD[saved]) setLocale(saved);
