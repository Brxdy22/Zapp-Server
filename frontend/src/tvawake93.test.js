import { test } from 'node:test';
import assert from 'node:assert/strict';
import { wanted, startAwake, holdAwake } from './tvawake.js';

test('wanted: a running element or a hold keeps the screen on; paused / ended / none do not', () => {
  assert.equal(wanted([], new Set()), false);
  assert.equal(wanted([{ paused: true, ended: false }], new Set()), false);
  assert.equal(wanted([{ paused: false, ended: true }], new Set()), false);
  assert.equal(wanted([{ paused: true }, { paused: false, ended: false }], new Set()), true);
  assert.equal(wanted([{ paused: true }], new Set(['trailer'])), true);
});

test('startAwake: web (no bridge) does nothing; TV calls awake only on change', async () => {
  assert.equal(startAwake({}), false);
  assert.equal(startAwake({ ZappApp: { exit() {} } }), false); // old APK: no awake()
  const media = [];
  const ls = {};
  globalThis.document = {
    querySelectorAll: () => media,
    addEventListener: (e, f) => (ls[e] = f),
  };
  const calls = [];
  const w = { ZappApp: { awake: (on) => calls.push(on) }, document: globalThis.document, addEventListener() {} };
  assert.equal(startAwake(w), true);
  const flush = () => new Promise((r) => setTimeout(r, 5));
  await flush();
  assert.deepEqual(calls, [false]); // first word: idle
  const v = { paused: false, ended: false };
  media.push(v);
  ls.play();
  ls.playing(); // burst: one check
  await flush();
  assert.deepEqual(calls, [false, true]);
  ls.playing();
  await flush();
  assert.deepEqual(calls, [false, true]); // no change: no call
  v.paused = true;
  ls.pause();
  await flush();
  assert.deepEqual(calls, [false, true, false]);
  holdAwake('trailer', true);
  await flush();
  holdAwake('trailer', false);
  await flush();
  assert.deepEqual(calls, [false, true, false, true, false]);
  delete globalThis.document;
});
