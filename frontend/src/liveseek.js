// Live rewind rules (player.svelte.js). Pure, unit-tested.
// The server keeps a sliding window (~2 min); hls.js sits LIVE_SYNC behind its newest segment. A seek behind that
// "live" point = rewound (DVR): hls.js live catch-up must be off, else it jumps back to live at its next playlist
// load (liveMaxLatencyDuration). Any seek counts: the seek bar, the native <video controls> bar, media keys, the
// PiP window. A seek before the window lands EDGE_PAD into it: the window slides one segment per playlist load,
// so a spot right at its start falls out while it buffers and hls.js would jump to live.

export const EDGE_PAD = 4; // s into the window from its oldest segment (two ~2 s segments)
export const BEHIND = 2; // s behind the live point that count as rewound

// Seek bar / skip target t -> where to seek (null = go live)
export function liveTarget(t, start, live) {
  if (t >= live - 1) return null;
  return Math.min(live, Math.max(start + EDGE_PAD, t));
}

// After any seek landed at cur: { dvr, to } (to = move here first: the spot was before the window)
export function seekAct(cur, start, live) {
  if (!(live > start)) return { dvr: false, to: null }; // no window yet (cold start)
  if (cur < start + 0.5) return { dvr: true, to: Math.min(live, start + EDGE_PAD) };
  return { dvr: cur < live - BEHIND, to: null };
}
