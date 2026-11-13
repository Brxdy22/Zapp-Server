import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { buildRows, totalOf, whyChip } from './searchrows.js';

const res = {
  q: 'christ mas',
  channels: { total: 1, items: [{ id: 3, name: 'Xmas TV' }] },
  movies: { total: 12, items: [{ id: 1, name: 'A' }, { id: 2, name: 'B', why: { t: 'kw', v: 'christmas' } }] },
  series: { total: 1, items: [{ id: 1, name: 'S' }] },
  people: { total: 1, items: [{ id: 77, name: 'P', n: 3 }] },
};

test('rows in render order, unique keys, see-all link keeps the query', () => {
  const r = buildRows(res);
  assert.deepEqual(r.map((x) => x.key), ['c3', 'movies1', 'movies2', 'movies-all', 'series1', 'p77']);
  assert.equal(new Set(r.map((x) => x.key)).size, r.length);
  assert.equal(r[3].href, '#/movies?q=christ%20mas');
  assert.equal(r[3].n, 12);
  assert.equal(r[5].href, '#/vod/person/77');
  assert.equal(totalOf(res), 15);
  assert.deepEqual(buildRows(null), []);
  // older server answer without people: still fine
  assert.equal(buildRows({ ...res, people: undefined }).length, 5);
});

test('why chips map to strings', () => {
  const en = JSON.parse(readFileSync(new URL('./locales/en.json', import.meta.url))).search;
  for (const t of ['kw', 'cast', 'dir', 'creator', 'coll', 'alt', 'genre', 'plot']) {
    const [k, vars] = whyChip({ t, v: 'x' });
    assert.ok(en.why[k.split('.').pop()], k);
    assert.equal(vars.v, 'x');
  }
  assert.equal(whyChip({ t: 'nope' }), null);
  assert.equal(whyChip(null), null);
});
