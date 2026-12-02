// dev113 (F5): Cast / AirPlay on the web (never on a TV: the Android TV app plays itself).
// air: Safari's AirPlay picker (webkit events, works for native HLS, direct play and, via castAlt, hls.js).
// remote: the Remote Playback API (Chrome / Edge: Google Cast; Chrome remotes MSE playback from the tab).
// No polling and no extra request: the browser reports device availability with an event / callback.
import { TV } from './tv.js';

const proto = typeof HTMLVideoElement !== 'undefined' ? HTMLVideoElement.prototype : {};
export const castKind = (() => {
  if (TV || typeof window === 'undefined') return '';
  if ('WebKitPlaybackTargetAvailabilityEvent' in window && 'webkitShowPlaybackTargetPicker' in proto) return 'air';
  if ('remote' in proto) return 'remote';
  return '';
})();

// ok: a device to cast to is there (button shows); on: playback is on a remote device now
export const CAST = $state({ ok: false, on: false });

/** Svelte action on every web <video>: follows device availability + the connected state. */
export function castWatch(v) {
  if (!castKind || !v) return;
  if (castKind === 'air') {
    const avail = (e) => (CAST.ok = e.availability === 'available');
    const wire = () => (CAST.on = !!v.webkitCurrentPlaybackTargetIsWireless);
    v.addEventListener('webkitplaybacktargetavailabilitychanged', avail);
    v.addEventListener('webkitcurrentplaybacktargetiswirelesschanged', wire);
    return {
      destroy() {
        v.removeEventListener('webkitplaybacktargetavailabilitychanged', avail);
        v.removeEventListener('webkitcurrentplaybacktargetiswirelesschanged', wire);
      },
    };
  }
  const r = v.remote;
  let id = null;
  const st = () => (CAST.on = r.state !== 'disconnected');
  r.addEventListener('connect', st);
  r.addEventListener('connecting', st);
  r.addEventListener('disconnect', st);
  r.watchAvailability((a) => (CAST.ok = a))
    .then((n) => (id = n))
    // background availability not supported here (e.g. Android data saver): show the button, prompt() decides
    .catch((e) => e?.name === 'NotSupportedError' && (CAST.ok = true));
  return {
    destroy() {
      r.removeEventListener('connect', st);
      r.removeEventListener('connecting', st);
      r.removeEventListener('disconnect', st);
      if (id !== null) r.cancelWatchAvailability(id).catch(() => {});
    },
  };
}

/** Button press: the browser's own device picker for this <video>. */
export function castPick(v) {
  if (!castKind || !v) return;
  if (castKind === 'air') return v.webkitShowPlaybackTargetPicker();
  v.remote.prompt().catch((e) => e?.name !== 'NotAllowedError' && console.warn('cast', e?.name, e?.message));
}

// hls.js on ManagedMediaSource (Safari 17+) sets disableRemotePlayback, else the MMS would not open: AirPlay
// would be gone. WebKit's way out: the HLS URL as a second <source>; AirPlay hands that to the receiver.
// Call right after hls.attachMedia (hls.js removes it again on detach / destroy). One element, no request.
export function castAlt(v, src) {
  if (castKind !== 'air' || !v || !v.disableRemotePlayback || typeof self.ManagedMediaSource === 'undefined') return;
  const s = document.createElement('source');
  s.type = 'application/x-mpegURL';
  s.src = src;
  v.appendChild(s);
  v.disableRemotePlayback = false;
}
