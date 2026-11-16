// Picture shape of a player <video>: fit (whole picture, bars), fill (cover, crops edges), stretch (no
// bars, distorts), zoom (fit scaled up: cuts the black frame of a letterboxed 4:3 / 21:9 picture).
// Kept per live channel (`ch:<id>`) and once for all VOD (`vod`) in localStorage. Main bundle: tiny,
// playIn applies it on each start; nothing runs otherwise.
export const MODES = ['fit', 'fill', 'stretch', 'zoom'];
const KEY = 'zapp.aspect';
const CAP = 300; // remembered keys (oldest go first)
const ZOOM = 1.2;

/** CSS of a mode: [object-fit, transform]. */
export function aspectStyle(m) {
  if (m === 'fill') return ['cover', ''];
  if (m === 'stretch') return ['fill', ''];
  if (m === 'zoom') return ['contain', `scale(${ZOOM})`];
  return ['', '']; // fit: the stylesheet's contain
}

/** The map with key set to m (fit = dropped), capped at max keys (insertion order: oldest first). */
export function aspectPut(map, key, m, max = CAP) {
  const out = { ...map };
  delete out[key];
  if (MODES.includes(m) && m !== 'fit') out[key] = m;
  const ks = Object.keys(out);
  for (let k = 0; k < ks.length - max; k++) delete out[ks[k]];
  return out;
}

let map = null;
function all() {
  if (!map) {
    try {
      map = JSON.parse(localStorage.getItem(KEY) || '{}') || {};
    } catch {
      map = {};
    }
  }
  return map;
}
export const aspectOf = (key) => (MODES.includes(all()[key]) ? all()[key] : 'fit');
export function applyAspect(el, m) {
  if (!el) return;
  const [fit, tr] = aspectStyle(m);
  el.style.objectFit = fit;
  el.style.transform = tr;
}
export function setAspect(key, m, el) {
  map = aspectPut(all(), key, m);
  try {
    localStorage.setItem(KEY, JSON.stringify(map));
  } catch {}
  applyAspect(el, m);
}
