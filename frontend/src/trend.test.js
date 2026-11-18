// node --test frontend/src/trend.test.js
// Trending sort (Movies + Series Sort by) (dev46); the 4K chip of the grids is gone since dev52.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { SORTS, DEF_SORT, okSort, menuSorts, parseRefine, refineHash, refineApi } from './vodfilter.js';
import * as VF from './vodfilter.js';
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

test('4K chip removed (dev52): no chip, no q4k in hash / API, a saved q4k flag is dropped, tile badge stays', () => {
  assert.equal(VF.parse4k, undefined);
  assert.equal(VF.q4kQ, undefined);
  const mv = src('./Movies.svelte');
  assert.doesNotMatch(mv, /q4kQ|parse4k|n4k|only4k|class="incoll q4k"/);
  assert.match(mv, /delete s\.q4k;/); // old sessionStorage state: ignored, never sent
  assert.match(mv, /coll: false \}/);
  assert.equal(JSON.parse(src('./locales/en.json')).vodfilter.only4k, undefined);
  assert.match(src('./qbadge.js'), /'4K': '4K'/); // the 4K tile badge (names / probe) stays
});

test('TV: filter row without the 4K chip, D-pad Right moves Genres -> In a collection, Left back', () => {
  const R = (left, top, w, h) => ({ left, top, right: left + w, bottom: top + h });
  const row = [R(40, 80, 90, 34), R(140, 80, 150, 34)]; // Genres, In a collection
  assert.equal(pick(row[0], [row[1]], 'right'), 0);
  assert.equal(pick(row[1], [row[0]], 'left'), 0);
});
