// VOD auto retry (VodPlayer): a failed movie / episode tries again by itself instead of stopping on an error.
// Pure rules here (tested in vodretry.test.js); the player does the work (release the old session first, then
// reopen at the last spot with the same mode and tracks). Nothing runs on the happy path.
//   net  (network drop, 404/410/5xx, ffmpeg job died, stall): same source after 1 s, 3 s; then the next source
//        (sources.js failed -> server fallback); no other source: one last try after 6 s; then the error.
//   busy (503 source busy, no source to move to): again after 4 s, 8 s; then "Source busy".
//   load (429 too many ffmpeg jobs): again after 10 s, 15 s; then the error.
//   hard (decode / unsupported / 4xx): the error at once.
// At most MAX automatic tries per title; the count resets after STEADY_MS of smooth playing.

export const NET = [1000, 3000];
export const LAST = 6000;
export const BUSY = [4000, 8000];
export const LOAD = [10000, 15000];
export const MAX = 8;
export const STALL_MS = 30000; // waiting this long (not seeking, not paused) after playing = a stall
export const STEADY_MS = 30000;

// kind of a failure: {status} HTTP code (0/undefined: none), {net} a network-type error, {code} media error code,
// {started} it had played already
export function kindOf({ status = 0, net = false, code = 0, started = false } = {}) {
  if (status === 503) return 'busy';
  if (status === 429) return 'load';
  if (status === 404 || status === 410 || status === 408 || status >= 500) return 'net';
  if (status >= 400) return 'hard';
  if (net || code === 2) return 'net';
  if (code === 4 && started) return 'net'; // was playing: the link went away, not an unsupported file
  return 'hard';
}

export function createRetry() {
  let same = 0,
    busy = 0,
    load = 0,
    last = false,
    total = 0;
  const go = (delay) => (total++, { act: 'retry', delay });
  return {
    // what to do for a failure of this kind: {act: 'retry', delay} | {act: 'source'} | {act: 'fail'}
    // 'nosrc': the player asked for the next source and none was left
    next(kind) {
      if (kind === 'hard' || total >= MAX) return { act: 'fail' };
      if (kind === 'net') return same < NET.length ? go(NET[same++]) : { act: 'source' };
      if (kind === 'nosrc') return last ? { act: 'fail' } : ((last = true), go(LAST));
      if (kind === 'busy') return busy < BUSY.length ? go(BUSY[busy++]) : { act: 'fail' };
      if (kind === 'load') return load < LOAD.length ? go(LOAD[load++]) : { act: 'fail' };
      return { act: 'fail' };
    },
    // moved to another source: its own same-source tries
    moved() {
      same = 0;
      last = false;
    },
    // played smoothly for a while (or the user pressed Retry / picked something): fresh counts
    reset() {
      same = busy = load = total = 0;
      last = false;
    },
    get tries() {
      return total;
    },
  };
}
