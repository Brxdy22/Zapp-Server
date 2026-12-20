import test from 'node:test';
import assert from 'node:assert/strict';
import { mergeGroups, splitChips } from './livechips.js';

test('mergeGroups keeps the ta flag (also when merged)', () => {
  const { chips } = mergeGroups([{ id: 1, name: 'News' }, { id: 2, name: 'NBA', ta: true }, { id: 3, name: 'nba', ta: true }]);
  assert.deepEqual(chips.map((c) => [c.name, !!c.ta]), [['News', false], ['NBA', true]]);
});

test('splitChips: normal row, Teamarr row, order kept', () => {
  const { main, ta } = splitChips([{ id: 1, name: 'A' }, { id: 2, name: 'B', ta: true }, { id: 3, name: 'C' }, { id: 4, name: 'D', ta: true }]);
  assert.deepEqual(main.map((c) => c.id), [1, 3]);
  assert.deepEqual(ta.map((c) => c.id), [2, 4]);
  assert.deepEqual(splitChips(null), { main: [], ta: [] });
});
