import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { holdFocus, HOLD_FRAMES } from './backfocus.js';

// dev127: Back from native live full screen left the onn on <body> (OK dead, no re-entry). holdFocus keeps the
// focus on the spot for a few frames when the WebView drops it late.
const BODY = { id: 'body' };
function rig({ spotOk = true } = {}) {
  const s = { act: BODY, full: false, frames: [], calls: [], spotOk };
  const grid = { id: 'grid' };
  const stage = { id: 'stage' };
  s.grid = grid;
  s.stage = stage;
  s.args = {
    spot: () => grid,
    alt: () => stage,
    full: () => s.full,
    active: () => s.act,
    focus: (el) => (s.calls.push(el.id), (el !== grid || s.spotOk) && (s.act = el)),
    raf: (f) => s.frames.push(f),
    lost: (a) => !a || a === BODY,
  };
  s.step = () => s.frames.shift()?.();
  return s;
}

test('focus goes to the spot at once', () => {
  const s = rig();
  holdFocus(s.args);
  assert.equal(s.act, s.grid);
  assert.deepEqual(s.calls, ['grid']);
});

test('dropped to <body> a frame later (WebView fix-up after html.np): put back on the spot', () => {
  const s = rig();
  holdFocus(s.args);
  s.act = BODY; // the late drop
  s.step();
  assert.equal(s.act, s.grid);
  s.step();
  assert.deepEqual(s.calls, ['grid', 'grid']); // focus kept: no extra calls
});

test('spot cannot take focus (hidden / gone): the stage', () => {
  const s = rig({ spotOk: false });
  holdFocus(s.args);
  assert.equal(s.act, BODY);
  s.step();
  assert.equal(s.act, s.stage);
});

test('parked on the stage while the spot was hidden: back to the spot once it shows', () => {
  const s = rig({ spotOk: false });
  holdFocus(s.args);
  s.step();
  assert.equal(s.act, s.stage);
  s.spotOk = true; // the spot shows again
  s.step();
  assert.equal(s.act, s.grid);
  const n = s.calls.length;
  s.step();
  assert.equal(s.calls.length, n); // kept: no extra calls
});

test('user moved focus meanwhile: left alone', () => {
  const s = rig();
  holdFocus(s.args);
  s.act = { id: 'other' };
  for (let k = 0; k < 5; k++) s.step();
  assert.equal(s.act.id, 'other');
});

test('stops after HOLD_FRAMES, at full screen again, or when cancelled', () => {
  let s = rig();
  holdFocus(s.args);
  let n = 0;
  while (s.frames.length && n < 1000) s.step(), n++;
  assert.equal(n, HOLD_FRAMES + 1);
  s = rig();
  holdFocus(s.args);
  s.full = true;
  s.step();
  assert.equal(s.frames.length, 0);
  s = rig();
  const stop = holdFocus(s.args);
  stop();
  s.act = BODY;
  s.step();
  assert.equal(s.act, BODY);
  assert.equal(s.frames.length, 0);
});

test('Player.svelte: TV backTo uses holdFocus (web: one plain focus)', () => {
  const src = readFileSync(new URL('./Player.svelte', import.meta.url), 'utf8');
  assert.match(src, /import \{ holdFocus \} from '\.\/backfocus\.js'/);
  assert.match(src, /const backTo = \(\) => \{\s*if \(!TV\) return focus\(backSpot\(\)\);/);
  assert.match(src, /holdFocus\(\{ spot: backSpot, alt: stage, full: \(\) => P\.full/);
});
