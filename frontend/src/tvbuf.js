// dev107 (P3): hls.js buffer sizes per mode. A 1 GB TV stick (Fire TV WebView) runs out of memory / source
// buffer quota long before a desktop: the TV keeps less media ahead and behind. The web keeps the old sizes.
// Seeking outside what is held still works: hls.js loads those fragments again (VOD: from the server, live
// rewind: from Zapp's 10 min server window), only the instant part gets shorter.

/** VOD (VodPlayer.svelte) hls.js buffer config. tv: the TV mode flag. */
export function vodBuf(tv) {
  return tv
    ? { maxBufferLength: 30, maxMaxBufferLength: 60, backBufferLength: 15, maxBufferSize: 30 * 1000 * 1000 }
    : { maxBufferLength: 60, maxMaxBufferLength: 120, backBufferLength: 60 }; // maxBufferSize: hls.js default 60 MB
}

/** Live: seconds of played video kept for instant rewind on the sound (active) tile. */
export const liveBack = (tv) => (tv ? 30 : 60);
