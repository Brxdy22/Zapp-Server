// Picture shape of a player <video>: fit (whole picture, bars), fill (cover, crops edges), stretch (no
// bars, distorts), zoom (fit scaled up: cuts the black frame of a letterboxed 4:3 / 21:9 picture).
// Kept per live channel (`ch:<id>`) and once for all VOD (`vod`) in localStorage. Main bundle: tiny,
// playIn applies it on each start; nothing runs otherwise.
// dev93: forced 16:9 and 4:3 (the picture drawn at that shape, as large as the box allows: object-fit fill plus a
// scale on the short side, from the element's own size; a ResizeObserver only while a forced mode is on), and a
// cycle (web key A, TV toolbox "Next" button) through every mode.
export const MODES = ['fit', 'fill', 'stretch', 'zoom', '169', '43'];
const FORCED = { 169: 16 / 9, 43: 4 / 3 };
const KEY = 'zapp.aspect';
const CAP = 300; // remembered keys (oldest go first)
const ZOOM = 1.2;

/** The mode after m in the cycle (unknown -> the one after fit). */
export const nextMode = (m) => MODES[(Math.max(0, MODES.indexOf(m)) + 1) % MODES.length];

/** Scale [sx, sy] that turns a w x h box (picture stretched to it) into the largest ratio-r box inside it. */
export function forcedScale(w, h, r) {
  if (!(w > 0 && h > 0 && r > 0)) return [1, 1];
  return w / h > r ? [(r * h) / w, 1] : [1, w / (r * h)];
}

/** CSS of a mode: [object-fit, transform]. w, h: element size (forced modes only). */
export function aspectStyle(m, w = 0, h = 0) {
  if (FORCED[m]) {
    const [sx, sy] = forcedScale(w, h, FORCED[m]);
    return ['fill', sx === 1 && sy === 1 ? '' : `scale(${+sx.toFixed(4)}, ${+sy.toFixed(4)})`];
  }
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
const RO = new WeakMap(); // element -> ResizeObserver (forced modes only)
function paint(el, m) {
  const [fit, tr] = aspectStyle(m, el.clientWidth, el.clientHeight);
  el.style.objectFit = fit;
  el.style.transform = tr;
}
export function applyAspect(el, m) {
  if (!el) return;
  paint(el, m);
  const ro = RO.get(el);
  if (FORCED[m] && globalThis.ResizeObserver) {
    if (ro) ro.disconnect();
    const o = new ResizeObserver(() => paint(el, m));
    o.observe(el);
    RO.set(el, o);
  } else if (ro) {
    ro.disconnect();
    RO.delete(el);
  }
}
export function setAspect(key, m, el) {
  map = aspectPut(all(), key, m);
  try {
    localStorage.setItem(KEY, JSON.stringify(map));
  } catch {}
  applyAspect(el, m);
}

/** Next mode for key (web A / TV toolbox): applies, saves and returns it. */
export function cycleAspect(key, el) {
  const m = nextMode(aspectOf(key));
  setAspect(key, m, el);
  return m;
}

/** Short on-picture label (the mode just picked by key), gone after a moment. Only on a key press. */
let osd = null;
export function aspectOsd(el, text) {
  const box = el?.parentElement;
  if (!box) return;
  clearTimeout(osd?.t);
  if (!osd || osd.d.parentElement !== box) {
    osd?.d.remove();
    const d = document.createElement('div');
    d.setAttribute('role', 'status');
    d.style.cssText =
      'position:absolute;top:12%;left:50%;transform:translateX(-50%);padding:6px 14px;border-radius:8px;background:rgba(0,0,0,.7);color:#fff;font-size:1.1em;pointer-events:none;z-index:5';
    box.appendChild(d);
    osd = { d, t: 0 };
  }
  osd.d.textContent = text;
  osd.t = setTimeout(() => (osd?.d.remove(), (osd = null)), 1200);
}
