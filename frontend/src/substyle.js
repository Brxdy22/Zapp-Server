// dev126 (F9 S4): subtitle look from Settings > Player (size + background box) for every subtitle the page draws:
// <video> text tracks (::cue: VOD subtitles on the web engine, live captions) and the TV app's page-drawn sidecar
// layer (nativeplay.js .npsub). The defaults (M + box) add nothing: the page renders exactly as before. One <style>,
// rewritten only when the CSS changes (a setting change), nothing runs while playing.
export const SUB_SIZES = { s: 0.8, m: 1, l: 1.25, xl: 1.5 };
const SHADOW = 'background:transparent;text-shadow:0 0 3px #000,0 0 3px #000,0 1px 2px #000';

/** CSS for size (s | m | l | xl) and bg (false = no box, outlined text); '' for the defaults. */
export function subCss(size, bg) {
  const f = SUB_SIZES[size] || 1;
  let c = '';
  // html .npsub: wins over nativeplay.js's own .npsub rule whatever order the two styles are added in
  if (f !== 1) c += `video::cue{font-size:${Math.round(f * 100)}%}html .npsub{font-size:${+(5 * f).toFixed(2)}vh}`;
  if (bg === false) c += `video::cue{${SHADOW}}html .npsub span{${SHADOW}}`;
  return c;
}

/** Put the subtitle style on the page (removed again for the defaults). */
export function applySub(size, bg, doc = globalThis.document) {
  if (!doc?.head) return;
  const c = subCss(size, bg);
  let el = doc.getElementById('zsub');
  if (!c) return el?.remove();
  if (!el) {
    el = doc.createElement('style');
    el.id = 'zsub';
    doc.head.appendChild(el);
  }
  if (el.textContent !== c) el.textContent = c;
}
