// dev114 (F6): online subtitle search, pure helpers (no DOM). Tested by osubs114.test.js.
import { norm } from './tracks.js';

export const LKEY = 'zapp.oslang'; // last language picked in the search dialog (this browser)
const CODE = /^[a-z]{2}(-[a-z]{2})?$/;

/** Search language: the dialog's last pick, else the Settings subtitle language (a code), else the UI
 *  language, else English. Always a 2-letter code (pt-br kept). */
export function firstLang(subLang, ui, saved = '') {
  for (const c of [saved, subLang, ui]) {
    const s = String(c || '').toLowerCase();
    if (s === 'pt-br') return s;
    const n = norm(s);
    if (s !== 'on' && CODE.test(n) && n.length === 2) return n;
  }
  return 'en';
}
