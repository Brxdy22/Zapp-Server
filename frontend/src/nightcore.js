// dev93: night mode presets, shared by nightpref.js (main bundle) and night.js (WebAudio, lazy). Pure.
export const PRESETS = ['off', 'subtle', 'balanced', 'night'];
const ok = (p) => PRESETS.includes(p);
/** The profile's preset: the server value wins, then this browser's copy, else off. */
export const pickPref = (server, local) => (ok(server) ? server : ok(local) ? local : 'off');
/** A preset name from anything (true = balanced, the pre-dev93 single setting; false / unknown = off). */
export const presetOf = (x) => (x === true ? 'balanced' : ok(x) ? x : 'off');
