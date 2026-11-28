// dev93: the profile's night mode preset (dev110: and the A/V sync offset) (off | subtle | balanced | night), saved per profile on the server
// (PUT /api/profiles/prefs; GET /api/profiles brings it with the profile list, no extra request) with this
// browser's copy as the fallback (old server, offline). Main bundle, tiny: a player start with Off does one
// string compare; night.js (WebAudio) is loaded only for another preset.
import { P, sfx } from './profiles.svelte.js';
import { PRESETS, pickPref } from './nightcore.js';
import { pickAv, clampAv } from './avoffset.js';
import { putPref } from './prefput.js';

const LS = 'zapp.night' + sfx;

let local; // this browser's copy, read once
export function nightPref() {
  if (local === undefined) {
    local = null;
    try {
      local = localStorage.getItem(LS);
    } catch {}
  }
  return pickPref(P.prefs?.night, local);
}

/** Store the profile's choice (local at once, the server in the background). */
export function saveNight(p) {
  if (!PRESETS.includes(p)) return;
  local = p;
  try {
    localStorage.setItem(LS, p);
  } catch {}
  putPref('night', p);
}

// dev110 (F2): A/V sync offset (ms of audio delay, avoffset.js), same storage pattern as the night preset
const LSA = 'zapp.avoff' + sfx;
let localAv;
export function avPref() {
  if (localAv === undefined) {
    localAv = null;
    try {
      localAv = localStorage.getItem(LSA);
    } catch {}
  }
  return pickAv(P.prefs?.avOffsetMs, localAv);
}
export function saveAv(ms) {
  ms = clampAv(ms);
  localAv = String(ms);
  try {
    localStorage.setItem(LSA, localAv);
  } catch {}
  putPref('avOffsetMs', ms);
}

let mod = null; // night.js once loaded
/** On each player start (live tile / VOD): the saved preset + A/V offset onto v. Both off and nothing loaded:
 * returns at once (no WebAudio graph, autoplay / mute / volume untouched). */
export function nightStart(v) {
  const p = nightPref();
  const ms = avPref();
  if (p === 'off' && !ms && !mod) return;
  const go = () =>
    (mod ||= import('./night.js'))
      .then((m) => {
        m.setNight(v, p);
        m.setAv(v, ms);
      })
      .catch(() => {});
  // the AudioContext needs a gesture first: before any tap / key the audio plays untouched, then the graph comes
  if ((p === 'off' && !ms) || navigator.userActivation?.hasBeenActive !== false) return go();
  const once = () => {
    removeEventListener('pointerdown', once, true);
    removeEventListener('keydown', once, true);
    go();
  };
  addEventListener('pointerdown', once, true);
  addEventListener('keydown', once, true);
}
