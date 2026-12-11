// 0.6-dev80.2: live seek back held (any seek path turns hls.js live catch-up off), seeks before the window
// land a little inside it, the docked Live tile has the window seek bar with its LIVE button.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { liveTarget, seekAct, EDGE_PAD, BEHIND } from './liveseek.js';

const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');

test('seek 60 s back from live = rewound, no move', () => {
  assert.deepEqual(seekAct(940, 894, 1000), { dvr: true, to: null });
});

test('seek at or near the live point = not rewound', () => {
  assert.deepEqual(seekAct(1000, 894, 1000), { dvr: false, to: null });
  assert.deepEqual(seekAct(1003, 894, 1000), { dvr: false, to: null }); // hls.js jump past sync point
  assert.equal(seekAct(1000 - BEHIND + 0.1, 894, 1000).dvr, false);
  assert.equal(seekAct(1000 - BEHIND - 0.1, 894, 1000).dvr, true);
});

test('seek before the window (native bar at 0:00) lands EDGE_PAD inside it, rewound', () => {
  assert.deepEqual(seekAct(0, 894, 1000), { dvr: true, to: 894 + EDGE_PAD });
  assert.deepEqual(seekAct(894.2, 894, 1000), { dvr: true, to: 894 + EDGE_PAD });
  assert.deepEqual(seekAct(895, 894, 1000), { dvr: true, to: null }); // inside: left where it is
});

test('no window yet (cold start): nothing', () => {
  assert.deepEqual(seekAct(0, 0, 0), { dvr: false, to: null });
  assert.deepEqual(seekAct(5, 10, 10), { dvr: false, to: null });
});

test('tiny window: the pad never passes the live point', () => {
  assert.equal(seekAct(0, 100, 102).to, 102);
  assert.equal(liveTarget(50, 100, 102), 102);
});

test('bar / skip target', () => {
  assert.equal(liveTarget(999.5, 894, 1000), null); // within 1 s of live = go live
  assert.equal(liveTarget(940, 894, 1000), 940);
  assert.equal(liveTarget(800, 894, 1000), 894 + EDGE_PAD); // Home / far left
});

test('player: every seek goes through onSeek, the bar uses the same rules', () => {
  const p = src('./player.svelte.js');
  assert.match(p, /addEventListener\('seeking', \(\) => \{[^}]*onSeek\(i\)/s);
  assert.match(p, /function onSeek\(i\)[\s\S]*seekAct\(r\.video\.currentTime, w\.start, w\.live\)[\s\S]*setDvr\(r, a\.dvr\)/);
  assert.match(p, /liveTarget\(t, st\.start, st\.live\)/);
  // rewound = no snap back to live; back at live = normal max latency
  assert.match(p, /liveMaxLatencyDuration = on \? 1e6 : LIVE_MAX\(r\)/);
});

test('dev86: Live dock tile seek bar at the bottom edge is its control bar (no native controls outside full screen)', () => {
  const pl = src('./Player.svelte');
  assert.match(pl, /\{#if act && t\.ch && !t\.error && !TV\}\s*<!--[\s\S]*?-->\s*<SeekBar dock=\{docked\} onfull=\{fullscreen\} \/>/);
  assert.doesNotMatch(pl, /<video[^>]*controls/); // dev90: no native controls, full screen = the stage with the Zapp bar
  assert.match(pl, /st\?\.requestFullscreen/);
  assert.doesNotMatch(pl, /webkit-media-controls-timeline/);
  const sb = src('./SeekBar.svelte');
  assert.doesNotMatch(sb, /lift/);
  assert.match(sb, /dock = false/);
  assert.match(sb, /bottom: 0;/);
  assert.match(sb, /onclick=\{live\}/); // go live
  assert.match(sb, /onclick=\{togglePlay\}/);
  assert.match(sb, /prefers-reduced-motion/);
});

test('dev80.3: seek bar range = the served playlist (grows with LIVE_DVR_SECONDS), back buffer stays bounded', () => {
  const p = src('./player.svelte.js');
  assert.match(p, /const start = f\?\.length \? f\[0\]\.start/); // oldest listed segment
  assert.match(p, /const BACK_ACTIVE = liveBack\(TV\);/); // older parts reload from the server window, not held in the browser
  assert.match(src('./tvbuf.js'), /liveBack = \(tv\) => \(tv \? 30 : 60\)/); // web 60 s as before, TV 30 s (dev107)
  assert.doesNotMatch(p, /backBufferLength: Infinity/);
});

test('dev80.3: 9 min back in a 10 min window is a rewind, not clamped', () => {
  // window ~620 s of segments, live point 12 s behind the newest
  const start = 0,
    live = 608;
  assert.equal(liveTarget(live - 540, start, live), live - 540);
  assert.deepEqual(seekAct(live - 540, start, live), { dvr: true, to: null });
  assert.deepEqual(seekAct(live - 700, start, live), { dvr: true, to: EDGE_PAD });
});
