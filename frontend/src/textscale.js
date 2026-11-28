// dev110 (F2): web text size (Settings > Layout on the web; TV keeps its own per-device size, tv.js TVTEXT). Same
// four steps as the TV, as a scale of the desktop's 16 px root font (rem sizes follow, px boxes stay): s 14.6,
// m 16 (default, nothing set), l 17.4, xl 19.2. Per profile (prefs webText) with this browser's copy as fallback.
import { TVTEXT } from './tv.js';

export const BASE = 16;
export const SIZES = Object.keys(TVTEXT); // s m l xl
export const okText = (v) => SIZES.includes(v);
/** Root font px for a size key (unknown = m). */
export const webText = (v) => Math.round(((BASE * (TVTEXT[v] || TVTEXT.m)) / TVTEXT.m) * 10) / 10;
/** Server value wins, then this browser's copy, else m. */
export const pickText = (server, local) => (okText(server) ? server : okText(local) ? local : 'm');
/** Apply to <html>: m clears the inline size (the stylesheet's own). */
export function applyText(v, el = document.documentElement) {
  el.style.fontSize = !okText(v) || v === 'm' ? '' : webText(v) + 'px';
}
