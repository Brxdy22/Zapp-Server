// dev110 (F2): A/V sync offset, per profile (prefs avOffsetMs, server profiles.py). Pure. Positive = audio later
// (a WebAudio DelayNode on the night-mode graph, night.js). Audio earlier would need the video delayed, which a
// <video> cannot do: the range is 0..+500 ms. 0 = no graph at all (nothing made, autoplay untouched).
export const AV_MAX = 500;
export const AV_STEP = 50;
/** Any value -> a valid offset (whole steps of 50, 0..500; junk = 0). */
export function clampAv(x) {
  const n = Math.round(Number(x) / AV_STEP) * AV_STEP;
  return Number.isFinite(n) ? Math.max(0, Math.min(AV_MAX, n)) : 0;
}
/** One step (dir -1 / +1) from ms. */
export const stepAv = (ms, dir) => clampAv(clampAv(ms) + (dir < 0 ? -AV_STEP : AV_STEP));
/** Server value wins (when valid), then this browser's copy, else 0. */
export function pickAv(server, local) {
  if (Number.isInteger(server) && clampAv(server) === server) return server;
  const l = local == null || local === '' ? NaN : Number(local);
  return Number.isFinite(l) ? clampAv(l) : 0;
}
/** Key on the offset slider -> new value, or null (key not used). Left / Right (and -/+) step, Home / Delete reset. */
export function avKey(key, ms) {
  if (key === 'ArrowLeft' || key === '-') return stepAv(ms, -1);
  if (key === 'ArrowRight' || key === '+' || key === '=') return stepAv(ms, 1);
  if (key === 'Home' || key === 'Delete' || key === '0') return 0;
  return null;
}
