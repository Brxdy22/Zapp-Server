// VOD auto retry (VodPlayer): a failed movie / episode tries again by itself and never stops on a passing error.
// Pure rules here (tested in vodretry.test.js); the player does the work (release the old session first, then
// reopen at the last spot with the same mode and tracks). Nothing runs on the happy path.
// Quick tries first:
//   net  (network drop, 404/410/5xx, ffmpeg job died, stall): same source after 1 s, 3 s; then the next source
//        (sources.js failed -> server fallback); no other source: one last try after 6 s.
//   busy (503 source busy, no source to move to): again after 4 s, 8 s.
//   load (429 too many ffmpeg jobs): again after 10 s, 15 s.
// Past those (or MAX quick tries per title): the loop, until it plays or the user leaves / picks something.
// Every ROUND_MS a new round over ALL sources (the server clears the title's failed marks, sources.js again);
// inside a round a net failure moves to the next source at once (one open per source per round).
//   hard (decode / unsupported at first start / 4xx): the error at once, no loop.
// Counts (and the loop) reset after STEADY_MS of smooth playing.

export const NET = [1000, 3000];
export const LAST = 6000;
export const BUSY = [4000, 8000];
export const LOAD = [10000, 15000];
export const MAX = 8; // quick tries per title before the loop
export const ROUND_MS = 30000;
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

const FAIL = { act: 'fail' };

export function createRetry() {
  let same = 0,
    busy = 0,
    load = 0,
    last = false,
    total = 0,
    loop = false,
    rounds = 0;
  const go = (delay) => (total++, { act: 'retry', delay });
  const round = () => ((loop = true), rounds++, { act: 'round', delay: ROUND_MS, n: rounds });
  return {
    // what to do for a failure of this kind: {act: 'retry', delay} | {act: 'source'} | {act: 'round', delay, n}
    // | {act: 'fail'} (hard only). 'nosrc': the player asked for the next source and none was left
    next(kind) {
      if (kind === 'hard' || !['net', 'nosrc', 'busy', 'load'].includes(kind)) return FAIL;
      if (!loop && total >= MAX) loop = true;
      if (loop) return kind === 'net' ? { act: 'source' } : round();
      if (kind === 'net') return same < NET.length ? go(NET[same++]) : { act: 'source' };
      if (kind === 'nosrc') return last ? round() : ((last = true), go(LAST));
      if (kind === 'busy') return busy < BUSY.length ? go(BUSY[busy++]) : round();
      return load < LOAD.length ? go(LOAD[load++]) : round();
    },
    // moved to another source: its own same-source tries
    moved() {
      same = 0;
      last = false;
    },
    // played smoothly for a while (or the user pressed Retry / picked something): fresh counts, loop off
    reset() {
      same = busy = load = total = rounds = 0;
      last = loop = false;
    },
    get tries() {
      return total + rounds;
    },
    get looping() {
      return loop;
    },
  };
}
