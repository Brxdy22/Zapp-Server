// dev137 regression: a live tile playing in the background (a music channel) hid every trailer on the title
// pages: no autoplay (fine) but also no Trailer button (manualOk refused live). Now the button stays and its press
// pauses the live tile first; a muted live tile no longer holds the autoplay off.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { gate, manualOk, lookOk } from './trgate.js';

const ID = 'dQw4w9WgXcQ';
const base = { id: ID, on: true, kid: false, saveData: false, vod: false, live: false, hidden: false, stopped: false };
const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');

test('live heard: no autoplay, but the Trailer button and the TMDB lookup stay', () => {
  const o = { ...base, live: true };
  assert.equal(gate(o), false);
  assert.equal(manualOk(o), true);
  assert.equal(lookOk(o), true);
  assert.equal(manualOk({ ...o, kid: true }), false);
  assert.equal(manualOk({ ...o, vod: true }), false);
});

test('Title.svelte: live counts for trailers only while heard; warm still waits for any live', () => {
  const s = src('./Title.svelte');
  assert.match(s, /live: liveOn && !LP\.muted && !LT_\[LP\.active\]\?\.autoMuted,/);
  assert.match(s, /!trEnv\.vod && !liveOn \? `/);
});

test('Title.svelte: Trailer press pauses a heard live tile (stored id and lazy lookup paths)', () => {
  const s = src('./Title.svelte');
  assert.match(s, /togglePlay as liveToggle \} from '\.\/player\.svelte\.js'/);
  assert.match(s, /function trLiveOff\(\) \{\n\s*if \(trEnv\.live && !LP\.paused\) liveToggle\(\);\n\s*\}/);
  assert.match(s, /trStop = false;\n\s*trLiveOff\(\);\n\s*trMan = true;/);
  assert.match(s, /\(trStop = false\), trLiveOff\(\), \(trMan = true\)/);
  // lazy button no longer hidden by live
  assert.doesNotMatch(s, /const trAsk = \$derived\([^;]*trEnv\.live/);
  // the busy effect still ends a trailer when live is resumed (heard) later
  assert.match(s, /if \(trBase\.vod \|\| trBase\.live\) untrack\(\(\) => \(trReady \|\| trMan\) && trEnd\('busy'\)\);/);
});
