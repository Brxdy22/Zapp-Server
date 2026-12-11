// dev137 regression: a live tile playing in the background (a music channel) hid every trailer on the title
// pages: no autoplay (fine) but also no Trailer button (manualOk refused live). Now the button stays and its press
// pauses the live tile first. dev138 (user rule): any playing live tile, muted or not, blocks the autoplay.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { gate, manualOk, lookOk } from './trgate.js';

const ID = 'dQw4w9WgXcQ';
const base = { id: ID, on: true, kid: false, saveData: false, vod: false, live: false, hidden: false, stopped: false };
const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');

test('live playing: no autoplay, but the Trailer button and the TMDB lookup stay', () => {
  const o = { ...base, live: true };
  assert.equal(gate(o), false);
  assert.equal(manualOk(o), true);
  assert.equal(lookOk(o), true);
  assert.equal(manualOk({ ...o, kid: true }), false);
  assert.equal(manualOk({ ...o, vod: true }), false);
});

test('Title.svelte (dev138): any playing live tile counts, muted or not; warm waits for it too', () => {
  const s = src('./Title.svelte');
  assert.match(s, /\n\s*live: liveOn,\n/);
  assert.doesNotMatch(s, /live: [^\n]*(LP\.muted|autoMuted)/);
  assert.match(s, /!trEnv\.vod && !liveOn \? `/);
});

test('Title.svelte: Trailer press pauses the playing live tile (stored id and lazy lookup paths)', () => {
  const s = src('./Title.svelte');
  assert.match(s, /togglePlay as liveToggle \} from '\.\/player\.svelte\.js'/);
  assert.match(s, /function trLiveOff\(\) \{\n\s*if \(trEnv\.live && !LP\.paused\) liveToggle\(\);\n\s*\}/);
  assert.match(s, /trStop = false;\n\s*trLiveOff\(\);\n\s*trMan = true;/);
  assert.match(s, /\(trStop = false\), trLiveOff\(\), \(trMan = true\)/);
  // lazy button no longer hidden by live
  assert.doesNotMatch(s, /const trAsk = \$derived\([^;]*trEnv\.live/);
  // the busy effect still ends a trailer when live is resumed later
  assert.match(s, /if \(trBase\.vod \|\| trBase\.live\) untrack\(\(\) => \(trReady \|\| trMan\) && trEnd\('busy'\)\);/);
});
