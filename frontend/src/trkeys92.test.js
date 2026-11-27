import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { TRK, trailerKey } from './trgate.js';

const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');

// dev92: paused live + trailer in the hero: Space / k pause / play the trailer; live stays paused, trailer stays
test('no trailer: player keys go to live', () => {
  TRK.toggle = null;
  assert.equal(trailerKey(), false);
});

test('trailer owns the toggle; remote play / pause only change the trailer when needed', () => {
  let paused = false;
  let n = 0;
  TRK.toggle = () => ((paused = !paused), n++);
  TRK.paused = () => paused;
  assert.equal(trailerKey(), true);
  assert.equal(paused, true);
  assert.equal(trailerKey('pause'), true); // already paused: used up, no change
  assert.equal(paused, true);
  assert.equal(trailerKey('play'), true);
  assert.equal(paused, false);
  assert.equal(trailerKey('play'), true); // already playing
  assert.equal(n, 2);
  TRK.toggle = null;
  TRK.paused = () => false;
});

test('Player asks the trailer before toggling live, Trailer registers and clears its slot', () => {
  const p = src('./Player.svelte');
  const keys = p.slice(p.indexOf('const pk ='), p.indexOf('if (pk) togglePlay()'));
  assert.match(keys, /TRK\.toggle && !document\.fullscreenElement\) return e\.preventDefault\(\), e\.repeat \|\| trailerKey\(\)/);
  assert.ok(keys.indexOf('trailerKey') < keys.indexOf('if (!P.ch) return'), 'trailer first, even with no live tile');
  assert.match(p, /&& !P\.full && TRK\.toggle\) return e\.repeat \|\| trailerKey\(ma\)/); // TV remote
  const tr = src('./Trailer.svelte');
  assert.match(tr, /TRK\.toggle = pauseToggle;/);
  assert.match(tr, /if \(TRK\.toggle !== pauseToggle\) return;\s+TRK\.toggle = null;/);
  // Play / Resume / Stop on the title page still end the trailer (unchanged)
  assert.match(src('./Title.svelte'), /trStop = true; \/\/ the trailer goes before the title starts/);
});
