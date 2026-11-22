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

import { bgAct, BG_STUCK, BG_GAP } from './wake.js';
test('bgAct: a playing tile is left alone; a stuck one rebuilds once per gap; off resets', () => {
  const st = {};
  let t = 1e6;
  assert.equal(bgAct(st, t, 10, true), 'none');
  for (let k = 1; k <= 5; k++) assert.equal(bgAct(st, (t += 2000), 10 + k * 2, true), 'none'); // moving
  const cur = 99;
  assert.equal(bgAct(st, (t += 2000), cur, true), 'none');
  assert.equal(bgAct(st, (t += BG_STUCK - 1000), cur, true), 'none');
  assert.equal(bgAct(st, (t += 1000), cur, true), 'rebuild');
  assert.equal(bgAct(st, (t += 2000), cur, true), 'none'); // clock restarts
  assert.equal(bgAct(st, (t += BG_STUCK), cur, true), 'none'); // inside the gap
  assert.equal(bgAct(st, (t += BG_GAP), cur, true), 'rebuild');
  assert.equal(bgAct(st, (t += 2000), cur, false), 'none');
  assert.equal(st.movedAt, 0);
});
