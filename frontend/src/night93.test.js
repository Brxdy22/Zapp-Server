import { test } from 'node:test';
import assert from 'node:assert/strict';
import { PRESETS, pickPref, presetOf } from './nightcore.js';

test('night presets: server wins, then local, else off; old boolean maps', () => {
  assert.deepEqual(PRESETS, ['off', 'subtle', 'balanced', 'night']);
  assert.equal(pickPref('night', 'subtle'), 'night');
  assert.equal(pickPref(undefined, 'subtle'), 'subtle');
  assert.equal(pickPref('loud', null), 'off');
  assert.equal(pickPref(null, null), 'off');
  assert.equal(presetOf(true), 'balanced');
  assert.equal(presetOf(false), 'off');
  assert.equal(presetOf('x'), 'off');
});

test('setNight: Off with no graph makes no AudioContext; a preset tunes and resumes on wake / key', async () => {
  let made = 0;
  let resumed = 0;
  const ls = {};
  const param = () => ({ value: 0 });
  class Ctx {
    state = 'suspended';
    constructor() {
      made++;
    }
    resume() {
      resumed++;
      return Promise.resolve();
    }
    destination = {};
    createMediaElementSource() {
      return { connect: (n) => (this.to = n), disconnect() {} };
    }
    createDynamicsCompressor() {
      const c = { threshold: param(), knee: param(), ratio: param(), attack: param(), release: param() };
      c.connect = (g) => g;
      return c;
    }
    createGain() {
      return { gain: param(), connect: (d) => d };
    }
  }
  globalThis.AudioContext = Ctx;
  globalThis.document = { hidden: false, addEventListener: (e, f) => (ls[e] = f) };
  globalThis.addEventListener = (e, f) => (ls[e] = f);
  const { setNight, nightOf, PARAMS } = await import('./night.js');
  const v = {};
  assert.equal(setNight(v, 'off'), true);
  assert.equal(made, 0); // no WebAudio for Off
  assert.equal(nightOf(v), 'off');
  assert.equal(setNight(v, 'night'), true);
  assert.equal(made, 1);
  assert.equal(nightOf(v), 'night');
  const n0 = resumed;
  ls.keydown(); // suspended after a TV wake: the next key resumes it
  ls.visibilitychange();
  ls.zappwake();
  assert.equal(resumed, n0 + 3);
  assert.equal(setNight(v, 'subtle'), true);
  assert.equal(made, 1); // one context
  assert.equal(nightOf(v), 'subtle');
  assert.equal(PARAMS.balanced[5], 1.6);
  setNight(v, 'off');
  assert.equal(nightOf(v), 'off');
  delete globalThis.AudioContext;
  delete globalThis.document;
  delete globalThis.addEventListener;
});
