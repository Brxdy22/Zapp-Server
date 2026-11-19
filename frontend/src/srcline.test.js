// node --test frontend/src/srcline.test.js
import test from 'node:test';
import assert from 'node:assert/strict';
import { srcOf, sameSrc } from './srcline.js';

test('srcOf: n of m only when it says something', () => {
  assert.deepEqual(srcOf({ n: 2, m: 3 }), { n: 2, m: 3 });
  assert.equal(srcOf({ n: 1, m: 1 }), null); // one source: no line
  assert.equal(srcOf({ n: null, m: 3 }), null); // not running yet
  assert.equal(srcOf({ n: 4, m: 3 }), null);
  assert.equal(srcOf({}), null);
  assert.equal(srcOf(null), null);
  assert.equal(srcOf({ n: '2', m: 3 }), null);
});

test('sameSrc', () => {
  assert.ok(sameSrc(null, null));
  assert.ok(sameSrc({ n: 1, m: 2 }, { n: 1, m: 2 }));
  assert.ok(!sameSrc({ n: 1, m: 2 }, { n: 2, m: 2 }));
  assert.ok(!sameSrc(null, { n: 1, m: 2 }));
});
