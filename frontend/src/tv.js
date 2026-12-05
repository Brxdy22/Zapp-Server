// TV mode flag: index.html sets html.tv before paint (Android TV app UA ZappTV/<ver>, ?tv=1 or localStorage zapp.tv=1).
export const TV = typeof document !== 'undefined' && document.documentElement.classList.contains('tv');

// TV text size (Settings > Layout, localStorage zapp.tvtext): root font px, layout untouched. 'm' is the
// default and sits above a desktop's 16 px (10-foot reading); index.html sets --tvfs from the same map.
export const TVTEXT = { s: 16, m: 17.5, l: 19, xl: 21 };
export const tvText = (v) => TVTEXT[v] || TVTEXT.m;

// TV scale: CSS zoom on <body> (tv.css, --tvzoom). getBoundingClientRect / clientX / innerWidth are screen px,
// style px (left/top/width of fixed boxes, scrollLeft) are screen px / zoom. Desktop: always 1.
export const zoom = () => (TV && +document.documentElement.style.getPropertyValue('--tvzoom')) || 1;
// Old CSS zoom model (Chrome < 128, eg Fire TV WebView 118): rects inside the zoomed <body> come back in
// style px already, not screen px. Detected once per zoom value (body rect wider than the window).
let zc = { z: 0, old: false };
export function oldZoom(z = zoom()) {
  if (z === 1) return false;
  if (zc.z !== z) zc = { z, old: document.body.getBoundingClientRect().width > innerWidth * 1.01 };
  return zc.old;
}
/** Screen px per rect px (1, or the zoom on the old model). */
export const rectScale = (z = zoom()) => (oldZoom(z) ? z : 1);
/** Divisor from rect px to style px (the zoom, or 1 on the old model). */
export const rz = (z = zoom()) => (oldZoom(z) ? 1 : z);
/** A rect in style px (divided by the TV zoom); the same rect on a desktop. */
export function unzoom(r, z = zoom()) {
  if (z === 1 || oldZoom(z)) return r;
  return { left: r.left / z, top: r.top / z, right: r.right / z, bottom: r.bottom / z, width: r.width / z, height: r.height / z, x: r.x / z, y: r.y / z };
}

// Live channel change keys on this TV (Settings > Layout, localStorage zapp.tvchkeys, per device): 'ch' = CH+/-
// only (D-pad Up/Down in full screen show the control bar), 'dpad' = CH+/- and D-pad Up/Down. Default: Fire TV
// ('AFT…' model or Amazon in the WebView UA; its remotes have no CH keys) 'dpad', every other TV 'ch'.
export const CHKEYS = 'zapp.tvchkeys';
export const fireTV = (ua) => /\bAFT[A-Z0-9]|\bAmazon\b|Fire ?TV/.test(ua || '');
export const chMode = (stored, ua) => (stored === 'ch' || stored === 'dpad' ? stored : fireTV(ua) ? 'dpad' : 'ch');
export function dpadZaps() {
  let v = null;
  try {
    v = localStorage.getItem(CHKEYS);
  } catch {}
  return chMode(v, typeof navigator === 'undefined' ? '' : navigator.userAgent) === 'dpad';
}
// dev129: poster of the player <video> elements: a 1x1 transparent GIF. Android WebView draws its default poster (a
// big grey play glyph, stretched to the element) on an empty <video> with none: after the TV app stopped native play
// (sleep / Home) the page turned opaque and that glyph filled the screen. Black stage instead.
export const NOPOSTER = 'data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7';
