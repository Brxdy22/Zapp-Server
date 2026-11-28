// dev110 (F2): web text size, storage side (textscale.js is the pure part). main.js applies it before the first
// mount (no text jump); Settings changes it.
import { P, sfx } from './profiles.svelte.js';
import { putPref } from './prefput.js';
import { pickText, applyText, okText } from './textscale.js';

const LS = 'zapp.webtext' + sfx;
const lsGet = () => {
  try {
    return localStorage.getItem(LS);
  } catch {
    return null;
  }
};
export const textPref = () => pickText(P.prefs?.webText, lsGet());
export const startText = () => applyText(textPref());
export function saveText(v) {
  if (!okText(v)) return;
  try {
    if (v === 'm') localStorage.removeItem(LS);
    else localStorage.setItem(LS, v);
  } catch {}
  applyText(v);
  putPref('webText', v);
}
