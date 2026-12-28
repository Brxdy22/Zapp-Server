import test from 'node:test';
import assert from 'node:assert/strict';
import { apiOf, find, active, stateText, bars } from './dl.js';

test('api path by kind', () => {
  assert.equal(apiOf('movie', 5), '/api/vod/movies/5/download');
  assert.equal(apiOf('episode', 7), '/api/vod/episodes/7/download');
});

test('state of an item', () => {
  const items = [{ kind: 'movie', id: 5, state: 'downloading', pct: 40 }];
  assert.deepEqual(stateText(find(items, 'movie', 5)), ['title.dlPct', { n: 40 }]);
  assert.deepEqual(stateText(find(items, 'episode', 5)), ['title.dlSave']);
  assert.equal(stateText({ state: 'failed' })[0], 'title.dlFailed');
  assert.equal(active(items), true);
  assert.equal(active([{ state: 'ready' }]), false);
});

test('cached ranges become bar segments', () => {
  assert.deepEqual(bars([[0, 0.25], [0.5, 0.5001]]), [{ left: 0, width: 25 }]);
  assert.deepEqual(bars(undefined), []);
});
