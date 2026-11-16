// node --test frontend/src/trend.test.js
// Trending sort (Movies + Series Sort by) and the 4K chip of the grids (dev46).
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { SORTS, DEF_SORT, okSort, menuSorts, parseRefine, refineHash, refineApi, parse4k, q4kQ } from './vodfilter.js';
import { pick } from './tvnav-core.js';

const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');
const q = (s) => new URLSearchParams(s);

test('Trending: a sort option after Most popular, default stays Most popular', () => {
  assert.equal(DEF_SORT, 'popular');
  assert.equal(SORTS[SORTS.indexOf('popular') + 1], 'trending');
  assert.ok(menuSorts(false).includes('trending'));
  assert.equal(okSort('trending'), 'trending');
  assert.equal(parseRefine(q('sort=trending')).sort, 'trending');
  const h = q('');
  refineHash(h, { sort: 'trending', r: '', ws: '' });
  assert.equal(h.toString(), 'sort=trending');
  const a = q('');
  refineApi(a, { sort: 'trending', r: '', ws: '' });
  assert.equal(a.toString(), 'sort=trending');
  const en = JSON.parse(src('./locales/en.json')).vodfilter;
  assert.equal(en.sort.trending, 'Trending this week');
  assert.equal(en.pill.trending, 'Trending');
  // saved per tab + profile like every other pick (sortpref okSort accepts it)
  assert.match(src('./sortpref.js'), /okSort\(localStorage\.getItem\(key\(kind\)\) \|\| DEF_SORT\)/);
});

test('4K chip: hash + API q4k=1, counts as a filter, Reset clears it, hidden with no 4K titles', () => {
  assert.equal(parse4k(q('q4k=1')), true);
  assert.equal(parse4k(q('q4k=0')), false);
  assert.equal(parse4k(q('')), false);
  const p = q('sort=name');
  q4kQ(p, true);
  assert.equal(p.toString(), 'sort=name&q4k=1');
  const p2 = q('');
  q4kQ(p2, false);
  assert.equal(p2.toString(), '');
  const mv = src('./Movies.svelte');
  assert.match(mv, /q4k: parse4k\(p\)/);
  assert.equal((mv.match(/q4kQ\(p, f\.q4k\);/g) || []).length, 2); // api() and hashQ()
  assert.match(mv, /\(f\.coll \? 1 : 0\) \+ \(f\.q4k \? 1 : 0\)/); // active count: Reset shows + clears
  assert.match(mv, /coll: false, q4k: false \}/); // DEF: reset() assigns it
  assert.match(mv, /\{#if n4k \|\| f\.q4k\}\s*<button class="incoll q4k" class:on=\{f\.q4k\}/); // a link with q4k=1 can still turn it off
  assert.match(mv, /n4k = K\.n4k = d\.q4k \|\| 0;/);
  assert.equal(JSON.parse(src('./locales/en.json')).vodfilter.only4k, '4K');
});

test('TV: the 4K chip sits in the filter row, D-pad Right moves 4K -> In a collection, Left back', () => {
  const R = (left, top, w, h) => ({ left, top, right: left + w, bottom: top + h });
  const row = [R(40, 80, 90, 34), R(140, 80, 60, 34), R(210, 80, 150, 34)]; // Genres, 4K, In a collection
  assert.equal(pick(row[1], [row[0], row[2]], 'right'), 1);
  assert.equal(pick(row[2], [row[0], row[1]], 'left'), 1);
  assert.equal(pick(row[1], [row[0], row[2]], 'left'), 0);
});
