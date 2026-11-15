import test from 'node:test';
import assert from 'node:assert/strict';
import { syncAgo } from './syncago.js';

test('syncAgo: now, minutes, hours, then the clock', () => {
  const now = 1_800_000_000_000;
  assert.deepEqual(syncAgo(now - 5e3, now), { key: 'sync.ago_now' });
  assert.deepEqual(syncAgo(now + 3e3, now), { key: 'sync.ago_now' }); // server clock a bit ahead
  assert.deepEqual(syncAgo(now - 61e3, now), { key: 'sync.ago_min', n: 1 });
  assert.deepEqual(syncAgo(now - 59 * 60e3, now), { key: 'sync.ago_min', n: 59 });
  assert.deepEqual(syncAgo(now - 2 * 3600e3, now), { key: 'sync.ago_h', n: 2 });
  assert.deepEqual(syncAgo(now - 7 * 3600e3, now), { key: 'at' });
});
