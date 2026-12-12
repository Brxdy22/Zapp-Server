// dev141 Settings > TV home rows helpers (tvrows-core.js)
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { rowsOf, liveOn, setLive, addRow, removeRow, moveRow, rowName, choices, ROWS_MAX } from './tvrows-core.js';

const G = [{ id: 10, name: 'News' }, { id: 20, name: 'Kids' }, { id: 30, name: 'Sports' }, { id: 40, name: 'Docs' }];
const C = [{ id: 2, name: 'Mine' }];

test('default = Live now only; explicit [] = nothing; junk dropped', () => {
  assert.deepEqual(rowsOf(undefined), [{ k: 'live' }]);
  assert.deepEqual(rowsOf(null), [{ k: 'live' }]);
  assert.deepEqual(rowsOf([]), []);
  assert.deepEqual(rowsOf('x'), []);
  assert.deepEqual(rowsOf([{ k: 'g:1' }, { k: 'g:1' }, { k: 'x:1' }, null, { k: 'live' }, { k: 'c:2' }, { k: 'g:3' }, { k: 'g:4' }]),
    [{ k: 'g:1' }, { k: 'live' }, { k: 'c:2' }, { k: 'g:3' }]);
});

test('live toggle, add (max 3), remove, move', () => {
  let r = setLive([], true);
  assert.ok(liveOn(r));
  for (const g of G) r = addRow(r, `g:${g.id}`);
  assert.deepEqual(r.map((x) => x.k), ['live', 'g:10', 'g:20', 'g:30']);
  assert.equal(r.length, ROWS_MAX + 1);
  assert.equal(addRow(r, 'c:2'), r); // full
  const e = [];
  assert.equal(addRow(e, 'live'), e); // live only via setLive
  assert.deepEqual(addRow([{ k: 'g:1' }], 'g:1'), [{ k: 'g:1' }]);
  r = moveRow(r, 'live', 1);
  assert.deepEqual(r.map((x) => x.k), ['g:10', 'live', 'g:20', 'g:30']);
  assert.equal(moveRow(r, 'g:10', -1), r);
  assert.equal(moveRow(r, 'g:30', 1), r);
  r = setLive(r, false);
  assert.deepEqual(r.map((x) => x.k), ['g:10', 'g:20', 'g:30']);
  assert.deepEqual(removeRow(r, 'g:20').map((x) => x.k), ['g:10', 'g:30']);
  assert.deepEqual(setLive(r, true).map((x) => x.k), ['live', 'g:10', 'g:20', 'g:30']);
});

test('names and picker choices come from the profile lists only', () => {
  assert.equal(rowName('live', G, C, 'Live now'), 'Live now');
  assert.equal(rowName('g:20', G, C, ''), 'Kids');
  assert.equal(rowName('c:2', G, C, ''), 'Mine');
  assert.equal(rowName('g:99', G, C, ''), null); // hidden / kid-blocked / gone group
  const ch = choices([{ k: 'g:10' }, { k: 'live' }], G.slice(0, 2), C);
  assert.deepEqual(ch, [{ k: 'g:20', name: 'Kids', coll: false }, { k: 'c:2', name: 'Mine', coll: true }]);
});
