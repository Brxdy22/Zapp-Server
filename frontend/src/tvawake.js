// dev93: TV screen keep-awake. The Android TV app (APK with window.ZappApp.awake) keeps the screen on only while
// something plays, so a paused player or an idle menu lets the TV dim / start its screensaver (OLED burn-in).
// Web (no ZappApp.awake): startAwake() returns at once, nothing is listened to. On TV: capture listeners on the
// document for the media events (they do not bubble), one coalesced check per burst, the bridge is called only
// when the answer changes. Non-<video> players (the YouTube trailer iframe) say so with holdAwake(key, on).

/** Playing = some media element runs (not paused, not ended) or a hold is on (trailer). Pure (tvawake.test.js). */
export function wanted(media, holds) {
  for (const m of media) if (m && !m.paused && !m.ended) return true;
  return holds.size > 0;
}

const EVENTS = ['play', 'playing', 'pause', 'ended', 'emptied', 'abort', 'error'];
const holds = new Set();
let app = null;
let last = null;
let queued = false;
let iv = 0;
const RECHECK = 30000; // while on: a player removed from the page fires its pause on a detached node (unseen)

function check() {
  queued = false;
  const on = wanted(document.querySelectorAll('video,audio'), holds);
  if (on && !iv) iv = setInterval(soon, RECHECK);
  else if (!on && iv) iv = (clearInterval(iv), 0);
  if (on === last) return;
  last = on;
  try {
    app.awake(on);
  } catch {}
}
function soon() {
  if (!app || queued) return;
  queued = true;
  setTimeout(check, 0); // one check per event burst (play + playing + a tile swap)
}

/** Once at start. w: the window (tests pass a stub). Returns true when the TV bridge is there. */
export function startAwake(w = globalThis.window) {
  const a = w?.ZappApp;
  if (!a || typeof a.awake !== 'function') return false;
  app = a;
  for (const e of EVENTS) w.document.addEventListener(e, soon, true);
  w.addEventListener('hashchange', soon); // page change (a player unmounted)
  soon(); // first answer: idle (the APK keeps the screen on until the page has spoken once)
  return true;
}

/** Keep the screen on while `on` for a player that is not a media element. No-op on the web. */
export function holdAwake(key, on) {
  if (on) holds.add(key);
  else holds.delete(key);
  soon();
}
