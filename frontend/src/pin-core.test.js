import test from 'node:test';
import assert from 'node:assert/strict';
import { step, run, valid, answer, MAX } from './pin-core.js';

test('arrow keys build the PIN', () => {
  assert.equal(run(['ArrowUp', 'ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight']), 'UUDLR');
  assert.equal(run(['Up', 'Left']), 'UL'); // old WebView key names
  assert.deepEqual(step('', 'ArrowDown'), { seq: 'D', act: 'add', used: true });
});

test('back deletes, back on empty closes', () => {
  assert.deepEqual(step('UD', 'Escape'), { seq: 'U', act: 'del', used: true });
  assert.deepEqual(step('U', 'Backspace'), { seq: '', act: 'del', used: true });
  assert.equal(step('', 'Escape').act, 'close');
  assert.equal(run(['ArrowUp', 'ArrowUp', 'Escape', 'ArrowLeft']), 'UL');
});

test('OK only when long enough; max length holds', () => {
  assert.equal(step('UDL', 'Enter').act, null);
  assert.equal(step('UDLR', 'Enter').act, 'ok');
  const full = 'U'.repeat(MAX);
  assert.deepEqual(step(full, 'ArrowDown'), { seq: full, act: null, used: true });
  assert.equal(run(Array(12).fill('ArrowLeft')).length, MAX);
});

test('other keys are not for the pad', () => {
  assert.deepEqual(step('UD', 'a'), { seq: 'UD', act: null, used: false });
  assert.equal(step('UD', 'MediaPlayPause').used, false);
});

test('valid', () => {
  assert.ok(valid('UDLR'));
  assert.ok(!valid('UDL'));
  assert.ok(!valid('UDLRUDLRU'));
  assert.ok(!valid('UDLRUDL'));
  assert.ok(valid('UDLRUD'));
  assert.ok(!valid('UDLX'));
  assert.ok(!valid(null));
});

test('server answers', () => {
  assert.deepEqual(answer(200, { ok: true }), { ok: true, wait: 0, bad: false });
  assert.deepEqual(answer(403, { code: 'bad_pin' }), { ok: false, wait: 0, bad: true });
  assert.deepEqual(answer(429, { wait: 8 }), { ok: false, wait: 8, bad: false });
  assert.equal(answer(429, null, '3').wait, 3);
});
