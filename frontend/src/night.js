// Night mode for one <video>: WebAudio DynamicsCompressor (loud parts down, quiet speech up). Toolbox chunk (and
// nightpref.js loads it on a start only when the profile's preset is not Off). The element's audio goes through the
// graph once a source is made (cannot be undone), so "off" just wires the source straight to the output again;
// with Off chosen and no graph yet, nothing is made (no WebAudio at all).
// dev93: three presets (Subtle / Balanced / Night). The context is resumed on wake (visibilitychange, the TV app's
// zappwake) and on the next tap / key: a TV wake or a background spell can leave it suspended (silent tile).
// Those listeners exist only once a graph does.
import { PRESETS, presetOf } from './nightcore.js';

export { PRESETS };
const G = new WeakMap(); // video -> {src, comp, gain, on}
let ctx = null;
// [threshold dB, knee dB, ratio, attack s, release s, make-up gain]; balanced = the pre-dev93 single setting
export const PARAMS = {
  subtle: [-28, 30, 3, 0.01, 0.25, 1.2],
  balanced: [-40, 20, 8, 0.005, 0.25, 1.6],
  night: [-50, 12, 12, 0.003, 0.2, 1.9],
};

export const nightOk = () => !!(globalThis.AudioContext || globalThis.webkitAudioContext);
/** The preset this element plays with ('off' when it has no graph or it is wired straight). */
export const nightOf = (v) => (G.get(v)?.on ? G.get(v).on : 'off');
export const nightOn = (v) => nightOf(v) !== 'off';

function resume() {
  if (ctx && ctx.state !== 'running' && !document.hidden) ctx.resume?.().catch?.(() => {});
}
function watch() {
  document.addEventListener('visibilitychange', resume);
  addEventListener('zappwake', resume);
  addEventListener('pointerdown', resume, { capture: true, passive: true });
  addEventListener('keydown', resume, { capture: true, passive: true });
}

function tune(g, p) {
  const [th, kn, ra, at, re, gain] = PARAMS[p];
  g.comp.threshold.value = th;
  g.comp.knee.value = kn;
  g.comp.ratio.value = ra;
  g.comp.attack.value = at;
  g.comp.release.value = re;
  g.gain.gain.value = gain;
}

/** Apply a preset (or true = balanced, false = off) to v. Best from a click (the context needs a gesture). */
export function setNight(v, preset) {
  const p = presetOf(preset);
  if (!v || !nightOk()) return false;
  let g = G.get(v);
  if (!g) {
    if (p === 'off') return true; // nothing to undo, nothing made
    try {
      const first = !ctx;
      ctx ||= new (globalThis.AudioContext || globalThis.webkitAudioContext)();
      if (first) watch();
      const src = ctx.createMediaElementSource(v);
      const comp = ctx.createDynamicsCompressor();
      const gain = ctx.createGain();
      comp.connect(gain).connect(ctx.destination);
      g = { src, comp, gain, on: 'off' };
      G.set(v, g);
    } catch {
      return false;
    }
  }
  resume();
  g.src.disconnect();
  if (p === 'off') g.src.connect(ctx.destination);
  else {
    tune(g, p);
    g.src.connect(g.comp);
  }
  g.on = p;
  return true;
}
