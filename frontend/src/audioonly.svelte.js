// dev110 (F2): audio-only mode for the live and VOD players (Toolbox toggle). This tab's session only
// (sessionStorage), never per profile: a fresh start shows video. Players register a getter of their hls.js
// instance(s) so the level choice follows a toggle at once; a new instance asks aoApply on MANIFEST_PARSED.
import { aoApply, aoRead } from './audioonly.js';

const KEY = 'zapp.audioonly';
const read = () => {
  try {
    return aoRead(sessionStorage.getItem(KEY));
  } catch {
    return false;
  }
};

class Ao {
  on = $state(read());
}
export const AO = new Ao();

const hlsOf = new Set(); // () => hls.js instance or null
/** A player's hls getter; returns the unregister function. */
export function aoRegister(get) {
  hlsOf.add(get);
  return () => hlsOf.delete(get);
}

export function setAudioOnly(on) {
  AO.on = !!on;
  try {
    if (AO.on) sessionStorage.setItem(KEY, '1');
    else sessionStorage.removeItem(KEY);
  } catch {}
  for (const get of hlsOf) aoApply(get(), AO.on);
}

/** For a new hls.js instance once its levels are known (MANIFEST_PARSED). */
export const aoStart = (h) => AO.on && aoApply(h, true);
