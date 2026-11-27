import { test } from 'node:test';
import assert from 'node:assert/strict';
import { MODES, nextMode, forcedScale, aspectStyle } from './aspect.js';
import { SPEEDS } from './toolbox.js';

test('aspect: 16:9 and 4:3 forced, cycle wraps through every mode', () => {
  assert.deepEqual(MODES, ['fit', 'fill', 'stretch', 'zoom', '169', '43']);
  assert.equal(nextMode('fit'), 'fill');
  assert.equal(nextMode('zoom'), '169');
  assert.equal(nextMode('169'), '43');
  assert.equal(nextMode('43'), 'fit');
  assert.equal(nextMode('bogus'), 'fill');
  // 4:3 in a 16:9 box: narrower, full height; 16:9 in a 4:3 box: full width, shorter
  const [sx, sy] = forcedScale(1600, 900, 4 / 3);
  assert.equal(sy, 1);
  assert.ok(Math.abs(sx - 0.75) < 1e-9);
  const [ax, ay] = forcedScale(800, 600, 16 / 9);
  assert.equal(ax, 1);
  assert.ok(Math.abs(ay - 0.75) < 1e-9);
  assert.deepEqual(forcedScale(0, 0, 1), [1, 1]);
  assert.deepEqual(aspectStyle('169', 1600, 900), ['fill', '']); // already 16:9: plain fill
  assert.deepEqual(aspectStyle('43', 1600, 900), ['fill', 'scale(0.75, 1)']);
});

test('speed list has 0.5x and stops at 2x', () => {
  assert.equal(SPEEDS[0], 0.5);
  assert.equal(SPEEDS.at(-1), 2);
  assert.ok(SPEEDS.includes(1));
});
