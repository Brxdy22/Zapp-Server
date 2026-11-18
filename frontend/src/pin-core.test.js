import test from 'node:test';
import assert from 'node:assert/strict';
import { step, run, valid, answer, entry, MAX, GUARD } from './pin-core.js';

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

// dev52: a TV (device token) setting the PIN got 403 {code:'device'} and the pad said "Wrong PIN"
test('a 403 that is not bad_pin is not a wrong PIN', () => {
  assert.deepEqual(answer(403, { error: 'not allowed for devices', code: 'device' }), { ok: false, wait: 0, bad: false, code: 'device' });
  assert.equal(answer(403, { code: 'admin' }).bad, false);
  assert.equal(answer(403, { code: 'kid' }).bad, false);
  assert.equal(answer(403, null).bad, true); // old server, no code
  assert.equal(answer(400, { code: 'bad_body' }).code, 'bad_body');
});

test('same D-pad run twice gives the same PIN; confirm flow matches it', () => {
  const keys = ['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight'];
  const a = run(keys),
    b = run(keys);
  assert.equal(a, 'UDLRUD'); // 7th and 8th dropped (MAX 6), the same both times
  assert.equal(a, b);
  const one = entry(a, '', true);
  assert.deepEqual(one, { act: 'again', first: a, pin: null });
  assert.deepEqual(entry(b, one.first, true), { act: 'send', first: a, pin: a });
  assert.equal(entry('UDLL', one.first, true).act, 'nomatch');
  assert.equal(entry('UDLL', one.first, true).first, ''); // start again
  assert.equal(entry('UDL', '', true).act, 'none');
  assert.deepEqual(entry('UDLR', '', false), { act: 'send', first: '', pin: 'UDLR' });
  // four-key run
  assert.equal(run(keys.slice(0, 4)), 'UDLR');
  assert.equal(entry(run(keys.slice(0, 4)), entry(run(keys.slice(0, 4)), '', true).first, true).act, 'send');
});

test('guard window', () => assert.ok(GUARD >= 200 && GUARD <= 400));

// dev51: the PIN is optional. Read the sources (Svelte files are not importable here).
import { readFileSync } from 'node:fs';
const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');

test('kid checkbox works with no PIN', () => {
  const s = src('./KidSettings.svelte');
  const box = s.match(/<input type="checkbox" checked=\{!!k\}[^>]*>/s)[0];
  assert.ok(!box.includes('P.k.pin'), 'kid on / off must not need a PIN');
  assert.ok(!s.includes('pinFirst'));
  assert.match(s, /disabled=\{ro \|\| busy \|\| !P\.k\.pin\}/); // Settings lock still needs one (dev52: read only on TV)
});

test('leaving a kid profile with no PIN is free; a PIN set later asks', () => {
  const p = src('./profiles.svelte.js');
  assert.match(p, /needsPin = \(\) => !!\(kidOf\(\) && P\.k\.pin\)/);
  const sw = src('./ProfileSwitch.svelte');
  assert.match(sw, /if \(a\.ok \|\| !a\.bad \|\| !kidOf\(\)\) return a;/);
  const en = JSON.parse(src('./locales/en.json'));
  assert.ok(en.kid.pinOpt && !en.kid.pinFirst);
  assert.ok(!/4 to 8/.test(en.kid.hint));
});
