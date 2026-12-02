// VOD text subtitles: the server's ffmpeg job writes each text track as WebVTT next to the HLS
// segments (no second upstream). While a track is on, this polls its new complete cue blocks
// (`.../subs/<i>?o=<offset>&j=<job>`) and adds them as VTTCues to one TextTrack on the <video>
// (native rendering, fullscreen too). Polls only while playing and the tab is visible; nothing runs
// while subtitles are off. dev120: on the TV app's native player `video` is the facade (nativeplay.js) whose
// addTextTrack gives a page-drawn layer with the same cues API.
import { parseVtt } from './tracks.js';

const EVERY = 3000; // ms between polls while playing
const tracks = new WeakMap(); // video -> its one TextTrack (addTextTrack cannot be undone)
const delays = new WeakMap(); // video -> subtitle delay in s (+ = later), toolbox
export const DELAY_MAX = 10;

/** Delay d rounded to 0.05 s and kept within +-DELAY_MAX. */
export const clampDelay = (d) => Math.max(-DELAY_MAX, Math.min(DELAY_MAX, Math.round((+d || 0) * 20) / 20));
export const subDelay = (video) => delays.get(video) || 0;

/** Shift the shown and the coming cues of video by d s (replaces the previous delay). */
export function setSubDelay(video, d) {
  d = clampDelay(d);
  const by = d - subDelay(video);
  delays.set(video, d);
  const tt = tracks.get(video);
  const c = tt?.cues;
  if (!by || !c) return d;
  for (let k = 0; k < c.length; k++) {
    const q = c[k];
    // end first when moving later (start may not pass end)
    if (by > 0) (q.endTime += by), (q.startTime += by);
    else (q.startTime = Math.max(0, q.startTime + by)), (q.endTime = Math.max(q.startTime, q.endTime + by));
  }
  tt.later?.(); // dev120: the native player's page-drawn layer (nativeplay.js SubLayer) re-times its next cue
  return d;
}

function trackOf(video) {
  let tt = tracks.get(video);
  if (!tt) {
    tt = video.addTextTrack('subtitles', 'Zapp', '');
    tracks.set(video, tt);
  }
  return tt;
}

function clear(tt) {
  const c = tt.cues;
  if (c) for (let k = c.length - 1; k >= 0; k--) tt.removeCue(c[k]);
}

/** Hide and empty the subtitle track of video (subtitles off). */
export function subsOff(video) {
  const tt = video && tracks.get(video);
  if (!tt) return;
  tt.mode = 'disabled';
  clear(tt);
}

/** Start feeding subtitle stream i (ffmpeg 0:s:i) of the title at base into video. Returns stop(). */
export function subsOn(video, base, i, vid = '') {
  const tt = trackOf(video);
  clear(tt);
  tt.mode = 'showing';
  const seen = new Set();
  let job = '';
  let off = 0;
  let timer = 0;
  let busy = false;
  let dead = false;
  let done = false;

  async function poll() {
    timer = 0;
    if (dead || busy) return;
    busy = true;
    try {
      const r = await fetch(`${base}/subs/${i}?o=${off}&j=${encodeURIComponent(job)}${vid ? `&v=${vid}` : ''}`, {
        cache: 'no-store',
      });
      const d = r.ok ? await r.json() : null;
      if (dead || !d) return;
      if (d.job !== job) (job = d.job), (done = false); // new ffmpeg run (seek far / restart): its file from 0
      off = d.next;
      done = !!d.done;
      if (d.text) {
        const Cue = globalThis.VTTCue;
        for (const c of parseVtt(d.text)) {
          const k = `${c.start.toFixed(2)}|${c.text}`;
          if (seen.has(k) || !Cue) continue;
          seen.add(k);
          try {
            const d = subDelay(video);
            tt.addCue(new Cue(Math.max(0, c.start + d), Math.max(0, c.end + d), c.text));
          } catch {}
        }
      }
    } catch {
    } finally {
      busy = false;
      schedule();
    }
  }
  function schedule(now = false) {
    if (dead || timer) return;
    if (video.paused || document.hidden) return; // resumes on play / visible
    // a finished job has written everything; keep a slow check for a seek restart
    timer = setTimeout(poll, now ? 0 : done ? EVERY * 5 : EVERY);
  }
  const wake = () => schedule(true);
  const onSeek = () => {
    clearTimeout(timer);
    timer = 0;
    schedule(true);
  };
  video.addEventListener('play', wake);
  video.addEventListener('seeked', onSeek);
  document.addEventListener('visibilitychange', wake);
  poll();

  return function stop() {
    dead = true;
    clearTimeout(timer);
    video.removeEventListener('play', wake);
    video.removeEventListener('seeked', onSeek);
    document.removeEventListener('visibilitychange', wake);
    subsOff(video);
  };
}

/** dev114 (F6): one whole cached WebVTT file (online subtitle, .../osubs/<id>.vtt) into video: one fetch, all
 *  cues at once (no polling; works in direct play too). Returns stop(). */
export function subsFile(video, url) {
  const tt = trackOf(video);
  clear(tt);
  tt.mode = 'showing';
  let dead = false;
  fetch(url)
    .then((r) => (r.ok ? r.text() : ''))
    .then((txt) => {
      if (dead || !txt) return;
      const Cue = globalThis.VTTCue;
      const d = subDelay(video);
      if (Cue)
        for (const c of parseVtt(txt))
          try {
            tt.addCue(new Cue(Math.max(0, c.start + d), Math.max(0, c.end + d), c.text));
          } catch {}
    })
    .catch(() => {});
  return function stop() {
    dead = true;
    subsOff(video);
  };
}
