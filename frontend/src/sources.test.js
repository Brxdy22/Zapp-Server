// node --test frontend/src/sources.test.js
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { nextIndex, failed, pick, list } from './sources.js';

test('menu keys wrap and jump', () => {
  assert.equal(nextIndex('ArrowDown', 0, 3), 1);
  assert.equal(nextIndex('ArrowDown', 2, 3), 0);
  assert.equal(nextIndex('ArrowUp', 0, 3), 2);
  assert.equal(nextIndex('ArrowUp', -1, 3), 1); // nothing focused yet
  assert.equal(nextIndex('Home', 2, 3), 0);
  assert.equal(nextIndex('End', 0, 3), 2);
  assert.equal(nextIndex('a', 0, 3), -1);
  assert.equal(nextIndex('ArrowDown', 0, 0), -1);
});

test('requests', async () => {
  const seen = [];
  globalThis.fetch = async (url, opt) => {
    seen.push([url, opt?.method || 'GET', opt?.body ?? null]);
    const b = opt?.body ? JSON.parse(opt.body) : {};
    if (b.account === 9) return { ok: false, status: 502, json: async () => ({ error: 'upstream error' }) };
    return { ok: true, status: 200, json: async () => ({ sources: [], left: b.failed === 2 }) };
  };
  assert.deepEqual(await list('/api/vod/movies/5'), { sources: [], left: false });
  await pick('/api/vod/movies/5', null);
  assert.equal(await failed('/api/vod/episodes/7', 2), true);
  assert.equal(await failed('/api/vod/episodes/7', undefined), false);
  await assert.rejects(pick('/api/vod/movies/5', 9), /upstream error/);
  globalThis.fetch = async () => {
    throw new Error('offline');
  };
  assert.equal(await failed('/api/vod/movies/5', 1), false); // never throws into the player
  assert.deepEqual(seen.slice(0, 4), [
    ['/api/vod/movies/5/sources', 'GET', null],
    ['/api/vod/movies/5/sources', 'POST', '{"account":null}'],
    ['/api/vod/episodes/7/sources', 'POST', '{"failed":2}'],
    ['/api/vod/episodes/7/sources', 'POST', '{"failed":null}'],
  ]);
});
