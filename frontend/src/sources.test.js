// node --test frontend/src/sources.test.js
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { nextIndex, failed, pick, list, cached, peek, nameOf } from './sources.js';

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

test('cached list: one request, pick updates it, errors are not kept', async () => {
  let n = 0;
  let fail = false;
  globalThis.fetch = async (url, opt) => {
    n++;
    if (fail) return { ok: false, status: 502, json: async () => ({ error: 'upstream error' }) };
    const b = opt?.body ? JSON.parse(opt.body) : {};
    return { ok: true, status: 200, json: async () => ({ sources: [{ account: 1, name: 'One' }, { account: 2, name: 'Two' }], pick: b.account ?? null }) };
  };
  const a = cached('/api/vod/movies/8');
  const b = cached('/api/vod/movies/8');
  assert.equal(a, b); // in flight: shared
  await a;
  assert.equal(n, 1);
  assert.equal(nameOf('/api/vod/movies/8', 2), 'Two');
  await pick('/api/vod/movies/8', 2);
  assert.equal((await cached('/api/vod/movies/8')).pick, 2); // the pick answer, no new GET
  assert.equal(n, 2);
  await cached('/api/vod/episodes/3');
  await pick('/api/vod/episodes/4', 1); // series-wide: other episodes' lists dropped
  assert.equal(peek('/api/vod/episodes/3'), null);
  fail = true;
  await assert.rejects(cached('/api/vod/movies/9'), /upstream error/);
  fail = false;
  assert.equal((await cached('/api/vod/movies/9')).sources.length, 2); // retried, not a kept error
});

test('uniq keeps the first of each account', async () => {
  const { uniq } = await import('./sources.js');
  const a = { account: 21, ext: 'mkv' };
  const b = { account: 21, ext: 'mp4' };
  const c = { account: 32, ext: '' };
  assert.deepEqual(uniq([a, b, c, a, { account: null }, null]), [a, c]);
  assert.deepEqual(uniq(undefined), []);
});

test('within: answers pass, a hang times out', async () => {
  const { within } = await import('./sources.js');
  assert.equal(await within(Promise.resolve(3), 50, 'slow'), 3);
  await assert.rejects(within(new Promise(() => {}), 20, 'slow'), /slow/);
  await assert.rejects(within(Promise.reject(new Error('no')), 50, 'slow'), /no/);
});
