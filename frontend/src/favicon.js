// Tab favicon in the accent colour: the top-left "Zapp" logo stacked top to bottom (Z a p p), letters as outlines
// (DejaVu Sans Bold, no font needed), transparent background. Built in memory as an SVG data URI and put on
// <link rel=icon type=image/svg+xml>: no request. public/favicon.svg = the same art in the default accent (fallback
// before this runs). Called by c3.svelte.js where the accent and theme are applied. Colours = --accent in App.svelte /
// accent.css. Browsers draw an SVG favicon at the tab's physical pixel size: 16 px on a 1x screen, where the stacked
// column is mud. So 1x screens get ZAPP16_PATH instead: "Za / pp" on two lines, DejaVu Bold shapes redrawn on the
// 16 px grid (whole pixels, crispEdges). Picked by devicePixelRatio, re-checked when the window moves screens.
export const ZAPP_PATH =
  'M25.7 1H38.3V3.3L30.3 13.1H38.5V16H25.5V13.6L33.5 3.9H25.7ZM32.2 23.6Q31.1 23.6 30.5 24Q29.9 24.4 29.9 25.2Q29.9 25.8 30.4 26.2Q30.9 26.6 31.7 26.6Q32.7 26.6 33.4 25.9Q34.1 25.2 34.1 24.1V23.6ZM37.7 22.3V28.7H34.1V27Q33.3 28.1 32.4 28.5Q31.5 29 30.2 29Q28.5 29 27.4 28Q26.3 27 26.3 25.3Q26.3 23.4 27.7 22.4Q29 21.5 31.9 21.5H34.1V21.2Q34.1 20.4 33.4 20Q32.7 19.6 31.3 19.6Q30.1 19.6 29.1 19.8Q28.2 20 27.3 20.5V17.8Q28.5 17.5 29.6 17.3Q30.8 17.2 31.9 17.2Q35 17.2 36.3 18.4Q37.7 19.6 37.7 22.3ZM29.6 40.1V46H26V30.5H29.6V32.1Q30.3 31.2 31.2 30.7Q32.1 30.2 33.3 30.2Q35.4 30.2 36.7 31.9Q38 33.5 38 36.1Q38 38.7 36.7 40.4Q35.4 42 33.3 42Q32.1 42 31.2 41.5Q30.3 41.1 29.6 40.1ZM31.9 32.8Q30.8 32.8 30.2 33.7Q29.6 34.5 29.6 36.1Q29.6 37.7 30.2 38.6Q30.8 39.4 31.9 39.4Q33.1 39.4 33.7 38.6Q34.3 37.7 34.3 36.1Q34.3 34.5 33.7 33.7Q33.1 32.8 31.9 32.8ZM29.6 57.1V63H26V47.5H29.6V49.1Q30.3 48.2 31.2 47.7Q32.1 47.2 33.3 47.2Q35.4 47.2 36.7 48.9Q38 50.5 38 53.1Q38 55.7 36.7 57.4Q35.4 59 33.3 59Q32.1 59 31.2 58.6Q30.3 58.1 29.6 57.1ZM31.9 49.8Q30.8 49.8 30.2 50.7Q29.6 51.5 29.6 53.1Q29.6 54.7 30.2 55.6Q30.8 56.4 31.9 56.4Q33.1 56.4 33.7 55.6Q34.3 54.7 34.3 53.1Q34.3 51.5 33.7 50.7Q33.1 49.8 31.9 49.8Z';

/** --accent per preset ('' = built-in blue): [dark theme, light theme]. Keep in step with accent.css / App.svelte. */
export const ACCENT_HEX = {
  '': ['#4cc3ff', '#0071aa'],
  teal: ['#2dd4bf', '#0f766e'],
  green: ['#4ade80', '#137333'],
  amber: ['#fbbf24', '#985700'],
  orange: ['#fb923c', '#b93d0b'],
  red: ['#f87171', '#c62828'],
  pink: ['#f472b6', '#b8175a'],
  violet: ['#a78bfa', '#6d28d9'],
};

export const accentHex = (accent, light) => (ACCENT_HEX[accent] || ACCENT_HEX[''])[light ? 1 : 0];

/** 16 px variant: Z a over p p, whole-pixel rectangles on a 16x16 grid. */
export const ZAPP16_PATH =
  'M1 0h7v2h-1v1h-1v1h-1v1h3v2H1V5h2V4h1V3h1V2H1zM9 1h5v1H9zM13 2h2v5h-2zM10 3h3v1h-3zM9 4h2v2H9zM10 6h3v1h-3zM1 8h2v8H1zM3 8h3v1H3zM5 9h2v4H5zM3 13h3v1H3zM9 8h2v8H9zM11 8h3v1h-3zM13 9h2v4h-2zM11 13h3v1h-3z';

export const favSvg = (hex, small = false) =>
  small
    ? `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" shape-rendering="crispEdges"><path fill="${hex}" d="${ZAPP16_PATH}"/></svg>`
    : `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><path fill="${hex}" d="${ZAPP_PATH}"/></svg>`;

export const favUri = (hex, small = false) =>
  'data:image/svg+xml,' + favSvg(hex, small).replace(/#/g, '%23').replace(/"/g, "'");

/** 16 px art below 1.5x (tab icon drawn at 16 physical px); the stacked art on high-DPI (32 px and up). */
export const smallIcon = (dpr) => !(dpr >= 1.5);

const HIDPI = '(min-resolution: 1.5dppx)';
let last = '';
let cur = null; // [accent, light] last asked for, for the screen-change re-run
let watching = false;
/** Point the tab icon at the logo in this accent / theme. No-op when nothing changed or outside a browser. */
export function setFavicon(accent, light) {
  if (typeof document === 'undefined') return;
  cur = [accent, light];
  if (!watching && typeof matchMedia === 'function') {
    // fires only when the window crosses 1.5x (moved to another screen, zoom): no polling
    watching = true;
    matchMedia(HIDPI).addEventListener?.('change', () => cur && setFavicon(...cur));
  }
  const href = favUri(accentHex(accent, light), smallIcon(globalThis.devicePixelRatio || 1));
  if (href === last) return;
  const link = document.querySelector('link[rel~=icon][type="image/svg+xml"]');
  if (!link) return;
  last = href;
  link.setAttribute('href', href);
}
