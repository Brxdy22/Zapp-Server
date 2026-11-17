import test from 'node:test';
import assert from 'node:assert/strict';
import { tileChips, pageChips, chipTitle, TILE_MAX } from './qbadge.js';

test('tile chips: name flag only (old server)', () => {
  assert.deepEqual(tileChips({ q: '4K' }), ['4K']);
  assert.deepEqual(tileChips({}), []);
  assert.deepEqual(tileChips(null), []);
});

test('tile chips: probe chips win over the name flag', () => {
  assert.deepEqual(tileChips({ q: '4K', qs: ['4K', 'HDR'] }), ['4K', 'HDR']);
  assert.deepEqual(tileChips({ qs: ['DV'] }), ['DV']);
  assert.deepEqual(tileChips({ q: '4K', qs: [] }), ['4K']);
});

test('tile chips: capped at 2', () => {
  assert.equal(TILE_MAX, 2);
  assert.deepEqual(tileChips({ qs: ['4K', 'DV', '5.1'] }), ['4K', 'DV']);
  assert.equal(tileChips({ qs: ['4K', 'HDR', 'x', 'y'] }).length, 2);
});

test('title page chips: qa, else q of details or seed', () => {
  assert.deepEqual(pageChips({ qa: ['4K', 'HDR10', '5.1'] }), ['4K', 'HDR10', '5.1']);
  assert.deepEqual(pageChips({ q: '4K' }), ['4K']);
  assert.deepEqual(pageChips(null, { q: '4K' }), ['4K']);
  assert.deepEqual(pageChips(null, null), []);
  assert.equal(chipTitle('DV'), 'Dolby Vision');
});
