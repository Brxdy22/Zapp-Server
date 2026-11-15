// node --test frontend/src/similar.test.js
import test from 'node:test';
import assert from 'node:assert/strict';
import { simId, seedOf, whenIdle } from './similar.js';

test('shelf id per kind', () => {
  assert.equal(simId('movie', 12), 'similar:movie:12');
  assert.equal(simId('series', 7), 'similar:series:7');
  assert.equal(simId('episode', 7), 'similar:movie:7'); // only the two kinds exist
});

test('card -> title seed', () => {
  assert.deepEqual(seedOf({ kind: 'movie', id: 3, name: 'A', year: 2001, rating: 7.1, poster: '/api/vod/poster/55' }),
    { id: 3, name: 'A', year: 2001, rating: 7.1, poster: 55 });
  assert.equal(seedOf({ id: 4, name: 'B', poster: '/api/vod/image/poster/abc.jpg' }).poster, null); // TMDB art: details fill it
  assert.deepEqual(seedOf({ id: 5 }), { id: 5, name: '', year: null, rating: null, poster: null });
});

test('idle run can be cancelled', async () => {
  let n = 0;
  const stop = whenIdle(() => n++);
  stop();
  whenIdle(() => n += 10);
  await new Promise((r) => setTimeout(r, 400));
  assert.equal(n, 10);
});
