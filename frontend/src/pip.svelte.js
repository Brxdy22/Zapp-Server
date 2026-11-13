// Picture in picture for the live tiles and the VOD player. Standard API, Safari presentation mode as fallback.
const proto = typeof HTMLVideoElement !== 'undefined' ? HTMLVideoElement.prototype : {};
export const pipOk =
  typeof document !== 'undefined' &&
  ((document.pictureInPictureEnabled && 'requestPictureInPicture' in proto) || 'webkitSetPresentationMode' in proto);

export const PIP = $state({ on: false });
if (pipOk) {
  // enter/leave do not bubble: capture on document sees them for every <video>
  document.addEventListener('enterpictureinpicture', () => (PIP.on = true), true);
  document.addEventListener('leavepictureinpicture', () => (PIP.on = false), true);
  document.addEventListener(
    'webkitpresentationmodechanged',
    (e) => (PIP.on = e.target?.webkitPresentationMode === 'picture-in-picture'),
    true,
  );
}

// The open VOD player's <video> (set by media.svelte.js), preferred by the P key over the live tile
let vod = null;
export const setPipVideo = (v) => (vod = v);
export const pipVideo = () => vod;

export function togglePip(v) {
  if (!pipOk || !v) return;
  if (v.webkitSetPresentationMode && !document.pictureInPictureEnabled) {
    v.webkitSetPresentationMode(v.webkitPresentationMode === 'picture-in-picture' ? 'inline' : 'picture-in-picture');
    return;
  }
  if (document.pictureInPictureElement === v) document.exitPictureInPicture().catch(() => {});
  else if (v.readyState >= 1) v.requestPictureInPicture().catch(() => {});
}
