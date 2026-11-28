// Night mode for one <video>: WebAudio DynamicsCompressor (loud parts down, quiet speech up). Toolbox chunk (and
// nightpref.js loads it on a start only when the profile's preset is not Off). The element's audio goes through the
// graph once a source is made (cannot be undone), so "off" just wires the source straight to the output again;
// with Off chosen and no graph yet, nothing is made (no WebAudio at all).
// dev93: three presets (Subtle / Balanced / Night). The context is resumed on wake (visibilitychange, the TV app's
// zappwake) and on the next tap / key: a TV wake or a background spell can leave it suspended (silent tile).
// Those listeners exist only once a graph does.
import { PRESETS, presetOf } from './nightcore.js';
import { clampAv } from './avoffset.js';

export { PRESETS };
const G = new WeakMap(); // video -> {src, comp, gain, delay, on, ms}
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

// dev110 (F2): A/V sync. The same graph gets a DelayNode (made on the first offset > 0) after the compressor:
// src -> [comp -> gain] -> [delay] -> out. Both Off on an element with a graph: src straight to the output.
function wire(g) {
  g.src.disconnect();
  g.gain.disconnect?.();
  const out = g.ms > 0 ? g.delay : ctx.destination;
  if (g.on !== 'off') {
    g.src.connect(g.comp);
    g.gain.connect(out);
  } else g.src.connect(out);
}

function graph(v) {
  let g = G.get(v);
  if (g) return g;
  const first = !ctx;
  ctx ||= new (globalThis.AudioContext || globalThis.webkitAudioContext)();
  if (first) watch();
  const src = ctx.createMediaElementSource(v);
  const comp = ctx.createDynamicsCompressor();
  const gain = ctx.createGain();
  comp.connect(gain);
  g = { src, comp, gain, delay: null, on: 'off', ms: 0 };
  G.set(v, g);
  return g;
}

/** Apply a preset (or true = balanced, false = off) to v. Best from a click (the context needs a gesture). */
export function setNight(v, preset) {
  const p = presetOf(preset);
  if (!v || !nightOk()) return false;
  let g = G.get(v);
  if (!g && p === 'off') return true; // nothing to undo, nothing made
  try {
    g ||= graph(v);
  } catch {
    return false;
  }
  resume();
  if (p !== 'off') tune(g, p);
  g.on = p;
  wire(g);
  return true;
}

/** dev110: the audio delay of v in ms (0 when it has no graph). */
export const avOf = (v) => G.get(v)?.ms || 0;

/** dev110: delay v's audio by ms (avoffset.js clamps; 0 with no graph: nothing made). */
export function setAv(v, ms) {
  ms = clampAv(ms);
  if (!v || !nightOk()) return false;
  let g = G.get(v);
  if (!g && !ms) return true;
  try {
    g ||= graph(v);
    if (ms && !g.delay) {
      g.delay = ctx.createDelay(1);
      g.delay.connect(ctx.destination);
    }
  } catch {
    return false;
  }
  resume();
  if (g.delay) g.delay.delayTime.value = ms / 1000;
  g.ms = ms;
  wire(g);
  return true;
}
