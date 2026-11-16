import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  DEF_SORT, SORTS, RATINGS, WATCH, okSort, okRating, okWatch, parseRefine, refineHash, refineApi, refineCount,
  menuMove, placeBox, placeSide, REL, menuSorts, sortForQuery,
} from './vodfilter.js';

const q = (s) => new URLSearchParams(s);

test('parse: defaults, new names, old links', () => {
  assert.deepEqual(parseRefine(q('')), { sort: 'popular', r: '', ws: '' }); // default: Most popular
  assert.deepEqual(parseRefine(q('sort=name_desc&minr=7&ws=progress')), { sort: 'name_desc', r: '7', ws: 'progress' });
  assert.equal(parseRefine(q('sort=popular&g=Drama')).sort, 'popular'); // Dashboard link
  assert.equal(parseRefine(q('sort=year')).sort, 'year'); // old default still valid
  assert.equal(parseRefine(q('r=7.5')).r, '7.5'); // old rating param
  assert.equal(parseRefine(q('minr=6&r=8')).r, '6');
  assert.deepEqual(parseRefine(q('sort=evil&minr=99&ws=nope')), { sort: DEF_SORT, r: '', ws: '' });
});

test('ok helpers', () => {
  assert.equal(okSort(undefined), DEF_SORT);
  assert.equal(okRating('0'), '');
  assert.equal(okRating('abc'), '');
  assert.equal(okRating('10'), '10');
  assert.equal(okWatch('watched'), 'watched');
  assert.equal(okWatch(undefined), '');
});

test('hash and api queries', () => {
  const h = q('');
  refineHash(h, { sort: DEF_SORT, r: '', ws: '' });
  assert.equal(h.toString(), '');
  const h2 = q('');
  refineHash(h2, { sort: 'rating', r: '7', ws: 'unwatched' });
  assert.equal(h2.toString(), 'sort=rating&minr=7&ws=unwatched');
  const a = q('');
  refineApi(a, { sort: 'added', r: '', ws: '' });
  assert.equal(a.toString(), 'sort=added'); // backend default is year
  const a2 = q('');
  refineApi(a2, { sort: 'year', r: '8', ws: 'watched' });
  assert.equal(a2.toString(), 'min_rating=8&ws=watched');
  // round trip
  const f = { sort: 'name_desc', r: '5', ws: 'progress' };
  const p = q('');
  refineHash(p, f);
  assert.deepEqual(parseRefine(p), f);
});

test('refine count', () => {
  assert.equal(refineCount({ r: '', ws: '' }), 0);
  assert.equal(refineCount({ r: '7', ws: 'watched' }), 2);
});

test('menu keys wrap', () => {
  assert.equal(menuMove('ArrowDown', -1, 4), 0);
  assert.equal(menuMove('ArrowDown', 3, 4), 0);
  assert.equal(menuMove('ArrowUp', 0, 4), 3);
  assert.equal(menuMove('ArrowUp', -1, 4), 3);
  assert.equal(menuMove('Home', 2, 4), 0);
  assert.equal(menuMove('End', 0, 4), 3);
  assert.equal(menuMove('x', 0, 4), -1);
  assert.equal(menuMove('ArrowDown', 0, 0), -1);
});

test('placeBox: right aligned, inside the viewport, flips up', () => {
  const r = { left: 1300, right: 1420, top: 60, bottom: 96 };
  const b = placeBox(r, 272, 420, 1600, 900);
  assert.equal(b.left, 1420 - 272);
  assert.equal(b.top, 102);
  assert.equal(b.w, 272);
  // phone: pill near the left edge, box clamped to the 16px gutter and the screen width
  const p = placeBox({ left: 10, right: 120, top: 60, bottom: 96 }, 272, 420, 400, 800);
  assert.equal(p.left, 16);
  const n = placeBox({ left: 0, right: 390, top: 60, bottom: 96 }, 500, 420, 400, 800);
  assert.equal(n.w, 368);
  assert.ok(n.left >= 16 && n.left + n.w <= 384);
  // near the bottom: opens upward
  const u = placeBox({ left: 100, right: 200, top: 700, bottom: 736 }, 272, 420, 1600, 760);
  assert.equal(u.top, undefined);
  assert.equal(u.bottom, 760 - 700 + 6);
});

test('placeSide: right, else left, else inline', () => {
  const row = { top: 300 };
  assert.equal(placeSide({ left: 1000, right: 1272 }, row, 220, 1600, 900).left, 1276);
  assert.equal(placeSide({ left: 1300, right: 1572 }, row, 220, 1600, 900).left, 1300 - 4 - 220);
  assert.equal(placeSide({ left: 16, right: 384 }, row, 220, 400, 800), null);
});

test('every sort, rating and watch value has its strings', () => {
  const en = JSON.parse(readFileSync(new URL('./locales/en.json', import.meta.url))).vodfilter;
  for (const s of SORTS) {
    assert.ok(en.sort[s], `sort.${s}`);
    assert.ok(en.pill[s], `pill.${s}`);
  }
  for (const w of WATCH) assert.ok(en.watch[w || 'all']);
  assert.equal(RATINGS[0], '');
  assert.ok(en.rating.min.includes('{n}'));
});

test('Best match sort: only with a query, default for new searches and q= links', () => {
  assert.equal(parseRefine(q('q=christmas')).sort, REL); // See all link from the search box
  assert.equal(parseRefine(q('q=christmas&sort=name')).sort, 'name');
  assert.equal(parseRefine(q('')).sort, DEF_SORT);
  assert.ok(menuSorts(true).includes(REL));
  assert.ok(!menuSorts(false).includes(REL));
  assert.equal(sortForQuery(DEF_SORT, false, true), REL); // typing starts a search
  assert.equal(sortForQuery('rating', false, true), 'rating'); // a picked sort stays
  assert.equal(sortForQuery(REL, true, false), DEF_SORT); // search cleared
  assert.equal(sortForQuery(DEF_SORT, true, true), DEF_SORT); // picked Newest while searching: kept
});

test('seriesMarks: finished episodes per series (finished or no resume spot)', async () => {
  const { seriesMarks } = await import('./vodfilter.js');
  const e = { 1: [1, 9, 50, 0], 2: [0.5, 9, 50, 300], 3: [0.95, 9, 50, 0], 4: [0.3, 9, 60, 100], 5: [1, 9, 0, 0] };
  assert.deepEqual(seriesMarks(e), { 50: 2, 60: 0 });
  assert.deepEqual(seriesMarks({}), {});
});

test('seriesMark: done, share or none', async () => {
  const { seriesMark } = await import('./vodfilter.js');
  assert.equal(seriesMark(undefined, 10), null);
  assert.equal(seriesMark(10, 10), 1);
  assert.equal(seriesMark(12, 10), 1);
  assert.equal(seriesMark(5, 10), 0.5);
  assert.equal(seriesMark(0, 10), 0.04);
  assert.equal(seriesMark(3, 0), 0.04); // unknown count: never done
  assert.equal(seriesMark(9.99, 10), 0.99);
});

test('saved tab sort is the default of links, hash and search clear', () => {
  const q = (s) => new URLSearchParams(s);
  assert.equal(parseRefine(q(''), 'name').sort, 'name'); // genre / service link without sort=
  assert.equal(parseRefine(q('sort=popular'), 'name').sort, 'popular'); // Top row link keeps its sort
  assert.equal(parseRefine(q('q=x'), 'name').sort, REL);
  assert.equal(parseRefine(q('sort=bogus'), 'rating').sort, 'rating');
  const h = new URLSearchParams();
  refineHash(h, { sort: 'name', r: '', ws: '' }, 'name');
  assert.equal(h.toString(), '');
  const h2 = new URLSearchParams();
  refineHash(h2, { sort: 'popular', r: '', ws: '' }, 'name');
  assert.equal(h2.toString(), 'sort=popular');
  assert.equal(sortForQuery('name', false, true, 'name'), REL);
  assert.equal(sortForQuery(REL, true, false, 'name'), 'name');
  assert.equal(okSort('x', 'added'), 'added');
});
