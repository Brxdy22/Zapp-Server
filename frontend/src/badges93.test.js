import { test } from 'node:test';
import assert from 'node:assert/strict';
import { infoChips, pageChips } from './qbadge.js';

test('info badges: new (nw) then subs (sb); no second "new" under a Just added tag; cheap on bare cards', () => {
  assert.deepEqual(infoChips(null), []);
  assert.deepEqual(infoChips({}), []);
  assert.deepEqual(infoChips({ nw: 1, sb: 1 }), ['new', 'subs']);
  assert.deepEqual(infoChips({ nw: 1, tag: 'Just added' }), []);
  assert.deepEqual(infoChips({ nw: 1, tag: 'New episodes' }), ['new']);
  assert.deepEqual(infoChips({ sb: 1 }), ['subs']);
  assert.deepEqual(pageChips({ qa: ['4K', 'DV', '5.1', 'SUB'] }), ['4K', 'DV', '5.1', 'SUB']);
});
