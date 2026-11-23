import { test } from 'node:test';
import assert from 'node:assert/strict';
import { movedHash, canFollow, follow, followPlay, MAX_HOPS } from './moved.js';

const loc = (hash) => ({
  hash,
  n: 0,
  replace(h) {
    this.hash = h;
    this.n++;
  },
});

test('movedHash swaps the id, keeps /play and the query', () => {
  assert.equal(movedHash('#/vod/movie/10', 'movie', 10, 20), '#/vod/movie/20');
  assert.equal(movedHash('#/vod/movie/10/play', 'movie', 10, 20), '#/vod/movie/20/play');
  assert.equal(movedHash('#/vod/episode/5/play?x=1', 'episode', 5, 6), '#/vod/episode/6/play?x=1');
  assert.equal(movedHash('#/vod/series/10', 'movie', 10, 20), null); // other kind
  assert.equal(movedHash('#/vod/movie/11', 'movie', 10, 20), null); // other title
  assert.equal(movedHash('#/movies', 'movie', 10, 20), null);
});

test('follow replaces the route once (no new history entry)', () => {
  const l = loc('#/vod/series/10');
  const m = new Map();
  assert.equal(follow('series', 10, 20, l, m), true);
  assert.equal(l.hash, '#/vod/series/20');
  assert.equal(l.n, 1);
  // the page remounts on 20 and gets id 20 back: nothing to follow (same id)
  assert.equal(follow('series', 20, 20, l, m), false);
  assert.equal(l.n, 1);
});

test('no loop: never back to an id already left', () => {
  const m = new Map();
  const l = loc('#/vod/movie/10');
  assert.equal(follow('movie', 10, 20, l, m), true);
  assert.equal(follow('movie', 20, 10, l, m), false); // 20 -> 10 would loop
  assert.equal(l.hash, '#/vod/movie/20');
  assert.equal(canFollow('movie', 20, 30, m), true);
});

test('chain capped at MAX_HOPS', () => {
  const m = new Map();
  const l = loc('#/vod/movie/1');
  let cur = 1;
  for (let i = 0; i < MAX_HOPS; i++) {
    assert.equal(follow('movie', cur, cur + 1, l, m), true, `hop ${i}`);
    cur++;
  }
  assert.equal(follow('movie', cur, cur + 1, l, m), false);
});

test('bad ids and other routes are ignored', () => {
  const m = new Map();
  for (const bad of [undefined, null, 0, -3, 1.5, '20', 10]) assert.equal(follow('movie', 10, bad, loc('#/vod/movie/10'), m), false);
  assert.equal(follow('movie', 10, 20, loc('#/live'), m), false); // user left the page already
  assert.equal(m.size, 0);
});

test('same hop again (a remount on the old id) is allowed', () => {
  const m = new Map();
  assert.equal(follow('movie', 10, 20, loc('#/vod/movie/10'), m), true);
  assert.equal(follow('movie', 10, 20, loc('#/vod/movie/10'), m), true);
  assert.equal(follow('movie', 10, 30, loc('#/vod/movie/10'), m), false);
});

test('followPlay: play route follows, mini player switches V in place', () => {
  const m = new Map();
  const V = { id: 5, kind: 'episode' };
  const l = loc('#/vod/episode/5/play');
  assert.equal(followPlay('episode', 5, 6, V, l, m), true);
  assert.equal(l.hash, '#/vod/episode/6/play');
  assert.equal(V.id, 5); // App sets V from the route
  const V2 = { id: 7, kind: 'movie' };
  const l2 = loc('#/dashboard');
  assert.equal(followPlay('movie', 7, 8, V2, l2, m), true);
  assert.equal(V2.id, 8);
  assert.equal(l2.n, 0);
  assert.equal(followPlay('movie', 8, undefined, V2, l2, m), false); // plain 404: no moved id
  assert.equal(followPlay('movie', 9, 10, { id: 1, kind: 'movie' }, l2, m), false); // another title plays now
});
