// Title and channel links that get the long press (hold OK) menu without their own handler (App.svelte
// listens for 'tvhold' / 'contextmenu' on them): #/vod/movie/<id>, #/vod/series/<id>, #/live/<id>.
// Own tiny module: App.svelte (desktop bundle) needs only this, so tvnav-core.js stays in the lazy TV chunk.
export const HOLD_HREF = /^#\/(?:vod\/(movie|series)|(live))\/(\d+)$/;
