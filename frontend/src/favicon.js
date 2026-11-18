// Tab favicon in the accent colour: the "Za / pp" Zapp logo on two lines, DejaVu Sans Bold shapes redrawn on a
// 16x16 grid (whole-pixel rectangles, crispEdges), transparent background. One design everywhere (dev60): the tab
// at any DPI, public/favicon.svg + favicon-32.png, the PWA / Apple icons and public/zapp-logo*.{svg,png} are all
// this grid (the big PNGs = the same cells scaled by whole numbers, so they stay sharp). Built in memory as an SVG
// data URI and put on <link rel=icon type=image/svg+xml>: no request. public/favicon.svg = the same art in the
// default accent (fallback before this runs). Called by c3.svelte.js where the accent and theme are applied.
// Colours = --accent in App.svelte / accent.css.
export const ZAPP_PATH =
  'M1 0h7v2h-1v1h-1v1h-1v1h3v2H1V5h2V4h1V3h1V2H1zM9 1h5v1H9zM13 2h2v5h-2zM10 3h3v1h-3zM9 4h2v2H9zM10 6h3v1h-3zM1 8h2v8H1zM3 8h3v1H3zM5 9h2v4H5zM3 13h3v1H3zM9 8h2v8H9zM11 8h3v1h-3zM13 9h2v4h-2zM11 13h3v1h-3z';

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

export const favSvg = (hex) =>
  `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" shape-rendering="crispEdges"><path fill="${hex}" d="${ZAPP_PATH}"/></svg>`;

export const favUri = (hex) => 'data:image/svg+xml,' + favSvg(hex).replace(/#/g, '%23').replace(/"/g, "'");

let last = '';
/** Point the tab icon at the logo in this accent / theme. No-op when nothing changed or outside a browser. */
export function setFavicon(accent, light) {
  if (typeof document === 'undefined') return;
  const href = favUri(accentHex(accent, light));
  if (href === last) return;
  const link = document.querySelector('link[rel~=icon][type="image/svg+xml"]');
  if (!link) return;
  last = href;
  link.setAttribute('href', href);
}
