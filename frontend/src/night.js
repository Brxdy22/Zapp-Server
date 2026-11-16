// Night mode for one <video>: WebAudio DynamicsCompressor (loud parts down, quiet speech up). Off by default,
// session only, toolbox chunk. The element's audio goes through the graph once a source is made (cannot be
// undone), so "off" just wires the source straight to the output again.
const G = new WeakMap(); // video -> {src, comp, gain, on}
let ctx = null;

export const nightOk = () => !!(globalThis.AudioContext || globalThis.webkitAudioContext);
export const nightOn = (v) => !!G.get(v)?.on;

/** Call from a click (the context needs a user gesture). */
export function setNight(v, on) {
  if (!v || !nightOk()) return false;
  let g = G.get(v);
  if (!g) {
    if (!on) return false;
    try {
      ctx ||= new (globalThis.AudioContext || globalThis.webkitAudioContext)();
      const src = ctx.createMediaElementSource(v);
      const comp = ctx.createDynamicsCompressor();
      comp.threshold.value = -40;
      comp.knee.value = 20;
      comp.ratio.value = 8;
      comp.attack.value = 0.005;
      comp.release.value = 0.25;
      const gain = ctx.createGain();
      gain.gain.value = 1.6;
      comp.connect(gain).connect(ctx.destination);
      g = { src, comp, on: false };
      G.set(v, g);
    } catch {
      return false;
    }
  }
  ctx.resume?.();
  g.src.disconnect();
  g.src.connect(on ? g.comp : ctx.destination);
  g.on = on;
  return true;
}
