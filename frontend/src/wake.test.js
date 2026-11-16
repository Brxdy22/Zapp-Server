import { test } from 'node:test';
import assert from 'node:assert/strict';
import { wakeAct, WAKE_MS } from './wake.js';

test('wakeAct: long spells only; system pause restarts, user pause stays, playing is checked', () => {
  assert.equal(wakeAct(5000, false, 0, 1000), 'none'); // short
  assert.equal(wakeAct(WAKE_MS, true, 2000, 1000), 'restart'); // paused while away
  assert.equal(wakeAct(600000, true, 500, 1000), 'none'); // user paused before leaving
  assert.equal(wakeAct(600000, false, 0, 1000), 'check');
  assert.equal(wakeAct(NaN, true, 2000, 1000), 'none');
});
