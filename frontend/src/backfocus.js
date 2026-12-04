// dev127: focus back after full screen ends (TV). Pure + injectable (backfocus127.test.js).
// Native live full screen (livenative.js) hides the page (html.np): the focused stage drops to <body> and the
// WebView can finish that drop a frame or more after Back put the focus back on the guide / dock tile. The onn
// (WebView 157) then sat on <body>: OK did nothing, so "OK on the same channel" never re-entered full screen.
// So: focus the spot now, then for a few frames put it back whenever focus is on <body> (one activeElement read
// per frame, stops at once when full screen comes back or the frames run out).
export const HOLD_FRAMES = 30; // ~0.5 s at 60 fps (longer on a slow box)

/**
 * spot(): where focus goes (the remembered spot, else the stage); called each time (the spot can go meanwhile).
 * alt(): fallback when the spot does not take focus. full(): full screen again (stop). active():
 * document.activeElement. lost(a): a is <body> / <html> / null. raf: requestAnimationFrame.
 */
export function holdFocus({ spot, alt = null, full, active, focus, raf, lost, frames = HOLD_FRAMES }) {
  focus(spot());
  let n = 0;
  let off = false;
  const tick = () => {
    if (off || full() || ++n > frames) return;
    const a = active();
    // on <body>, or parked on the stage fallback while the real spot was still hidden: try the spot again
    if (lost(a) || (alt && a === alt() && spot() !== a)) {
      focus(spot());
      if (alt && lost(active())) focus(alt()); // the spot cannot take focus (hidden / gone): the stage
    }
    raf(tick);
  };
  raf(tick);
  return () => (off = true); // stop (a newer hold took over)
}
