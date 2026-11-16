// node --test frontend/src/guideinfo.test.js
import test from 'node:test';
import assert from 'node:assert/strict';
import { progState, shortDur, firstLine } from './guideinfo.js';

const M = 60000;

test('progState: now / next / past / no data', () => {
  const p = { s: 0, e: 60 * M };
  assert.deepEqual(progState(p, 15 * M), { at: 'now', f: 0.25, leftMin: 45 });
  assert.deepEqual(progState(p, 59.5 * M), { at: 'now', f: 59.5 / 60, leftMin: 1 });
  assert.deepEqual(progState(p, -10 * M), { at: 'next', inMin: 10 });
  assert.deepEqual(progState(p, -1000), { at: 'next', inMin: 1 });
  assert.deepEqual(progState(p, 60 * M), { at: 'past' });
  assert.equal(progState({ none: true, s: 0, e: 1 }, 0), null);
  assert.equal(progState(null, 0), null);
  assert.equal(progState({ s: 5, e: 5 }, 5), null);
});

test('shortDur', () => {
  assert.equal(shortDur(45), '45 m');
  assert.equal(shortDur(60), '1 h');
  assert.equal(shortDur(125), '2 h 5 m');
});

test('firstLine: first sentence, collapsed spaces, capped', () => {
  assert.equal(firstLine('  The news of the day,   told live.  More here. '), 'The news of the day, told live.');
  assert.equal(firstLine('Live. A show about many things in the city'), 'Live. A show about many things in the city');
  assert.equal(firstLine(''), '');
  assert.equal(firstLine(null), '');
  const long = 'word '.repeat(80);
  const out = firstLine(long, 50);
  assert.ok(out.length <= 50 && out.endsWith('…'));
});
