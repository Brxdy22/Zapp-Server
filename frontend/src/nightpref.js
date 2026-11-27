// dev93: the profile's night mode preset (off | subtle | balanced | night), saved per profile on the server
// (PUT /api/profiles/prefs; GET /api/profiles brings it with the profile list, no extra request) with this
// browser's copy as the fallback (old server, offline). Main bundle, tiny: a player start with Off does one
// string compare; night.js (WebAudio) is loaded only for another preset.
import { P, sfx } from './profiles.svelte.js';
import { PRESETS, pickPref } from './nightcore.js';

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
  P.prefs = { ...(P.prefs || {}), night: p };
  fetch('/api/profiles/prefs', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ night: p }),
  }).catch(() => {});
}

let mod = null; // night.js once loaded
/** On each player start (live tile / VOD): the saved preset onto v. Off and nothing loaded: returns at once. */
export function nightStart(v) {
  const p = nightPref();
  if (p === 'off' && !mod) return;
  const go = () => (mod ||= import('./night.js')).then((m) => m.setNight(v, p)).catch(() => {});
  // the AudioContext needs a gesture first: before any tap / key the audio plays untouched, then the graph comes
  if (p === 'off' || navigator.userActivation?.hasBeenActive !== false) return go();
  const once = () => {
    removeEventListener('pointerdown', once, true);
    removeEventListener('keydown', once, true);
    go();
  };
  addEventListener('pointerdown', once, true);
  addEventListener('keydown', once, true);
}
