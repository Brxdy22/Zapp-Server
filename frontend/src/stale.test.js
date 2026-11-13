// node --test frontend/src/stale.test.js
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { isChunkError, shouldReload, watchChunks } from './stale.js';

const mem = () => {
  const m = new Map();
  return { getItem: (k) => m.get(k) ?? null, setItem: (k, v) => m.set(k, v) };
};

test('chunk load errors are recognised (Chrome, Safari, Firefox)', () => {
  assert.ok(isChunkError(new TypeError('Failed to fetch dynamically imported module: https://h/assets/Title-a1.js')));
  assert.ok(isChunkError(new TypeError('Importing a module script failed.')));
  assert.ok(isChunkError(new TypeError('error loading dynamically imported module: https://h/assets/x.js')));
  assert.ok(isChunkError('Unable to preload CSS for /assets/x.css'));
  assert.ok(!isChunkError(new Error('HTTP 502')));
  assert.ok(!isChunkError(undefined));
});

test('reload once, then not again for a while', () => {
  const s = mem();
  assert.equal(shouldReload(100000, s), true);
  assert.equal(shouldReload(110000, s), false); // reloaded page fails too: no loop
  assert.equal(shouldReload(200000, s), true);
  const broken = { getItem: () => { throw new Error('denied'); } };
  assert.equal(shouldReload(1, broken), false);
});

test('watchChunks reloads on a failed lazy import only', () => {
  const ev = {};
  let n = 0;
  const w = {
    sessionStorage: mem(),
    location: { reload: () => n++ },
    addEventListener: (k, f) => (ev[k] = f),
  };
  watchChunks(w);
  ev.unhandledrejection({ reason: new Error('HTTP 502') });
  assert.equal(n, 0);
  ev.unhandledrejection({ reason: new TypeError('Failed to fetch dynamically imported module: x') });
  assert.equal(n, 1);
  let prevented = false;
  ev['vite:preloadError']({ preventDefault: () => (prevented = true) });
  assert.ok(prevented);
  assert.equal(n, 1); // guard
});
