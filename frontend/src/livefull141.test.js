// dev141: #/live/<ch>/full deep link route (livefull.js)
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { liveFull } from './livefull.js';

test('full-screen live route: only the exact shape', () => {
  assert.equal(liveFull('#/live/12/full'), 12);
  assert.equal(liveFull('#/live/12/full/'), 12);
  assert.equal(liveFull('#live/7/full'), 7);
  assert.equal(liveFull('#/live/12/full?x=1'), 12);
  for (const h of ['#/live/12', '#/live', '#/live/0/full', '#/live/abc/full', '#/live/12/fullx', '#/vod/movie/12/full',
    '#/live/12/full/more', '', null, undefined, '#/live/1234567890/full'])
    assert.equal(liveFull(h), null, String(h));
});
