// dev111 (F3): smart home rows from saved Refine filters: list ops, filter <-> stored <-> query round trip (the row
// asks what the grid asks), names, auto layout box, wiring of Movies / VodMenu / DashCatalog / Settings / SmartRow.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import * as S from './smartrows.js';
import { parseFilter, filterApi, filterHash } from './vodfilter.js';
import { withAuto } from './boxauto.js';

const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');
const F = (o = {}) => ({ sort: 'popular', r: '', ws: '', q: '', c: '', yf: '', yt: '', g: [], gm: 'all', coll: false, ...o });
const tr = (k) => ({ 'smart.movies': 'movies', 'smart.series': 'series', 'smart.inColl': 'in a collection', 'vodfilter.sort.popular': 'Most popular', 'vodfilter.watch.unwatched': 'Unwatched' })[k] ?? k;

test('filterApi / filterHash = the old Movies.svelte builders', () => {
  const f = F({ sort: 'rating', r: '7', ws: 'unwatched', q: '  star  wars ', c: 'Kids', yf: '1990', yt: '1999', g: ['Action', 'Comedy'], gm: 'any', coll: true });
  assert.equal(filterApi(f), 'sort=rating&min_rating=7&ws=unwatched&q=star+wars&category=Kids&year_from=1990&year_to=1999&genre=Action%2CComedy&gmode=any&coll=1');
  assert.equal(filterHash(f, 'popular'), 'sort=rating&minr=7&ws=unwatched&q=star+wars&c=Kids&yf=1990&yt=1999&g=Action%2CComedy&gm=any&coll=1');
  assert.equal(filterHash(F(), 'popular'), ''); // defaults left out
  assert.equal(filterHash(F(), null), 'sort=popular'); // null: sort always written
  assert.equal(filterApi(F({ sort: 'year', yf: 'abc' })), ''); // backend default sort, bad year out
  const back = parseFilter(new URLSearchParams(filterHash(f, 'popular')), 'popular', true);
  assert.deepEqual(back, { ...f, q: 'star wars' });
  assert.equal(parseFilter(new URLSearchParams('coll=1'), 'popular', false).coll, false); // series: no coll
});

test('stored filter round trip: grid state -> stored -> row query == grid query', () => {
  for (const f of [F(), F({ sort: 'added', g: ['Drama'] }), F({ sort: 'relevance', q: 'christmas', r: '6.5' }), F({ yf: '2000', ws: 'progress', coll: true, c: 'Docs' })]) {
    const st = S.toStored(f);
    assert.equal(st.sort, f.sort);
    assert.ok(!('page' in st));
    const back = S.fromStored(st, 'movie');
    assert.equal(filterApi(back), filterApi(f));
    const row = { id: 'a', name: 'x', kind: 'movie', on: true, f: st };
    const q = filterApi(f);
    assert.equal(S.rowUrl(row), `/api/vod/movies/row${q ? '?' + q : ''}`);
    assert.ok(S.rowHref(row).startsWith('#/movies?sort='));
    assert.deepEqual(parseFilter(new URLSearchParams(S.rowHref(row).split('?')[1]), 'name', true), back); // See all opens the same filter
  }
  assert.deepEqual(S.toStored(F({ g: ['A', 'B'] })).g, ['A', 'B']);
  const sr = { id: 's', name: 'x', kind: 'series', on: true, f: { sort: 'name', coll: '1', g: ['Crime'] } };
  assert.equal(S.rowUrl(sr), '/api/vod/series/row?sort=name&genre=Crime'); // series never send coll
  assert.equal(S.rowHref(sr), '#/series?sort=name&g=Crime');
  // stale / junk stored values degrade like an old link (server answers empty for a gone genre: row hides)
  assert.equal(S.rowUrl({ kind: 'movie', f: { sort: 'bogus', minr: '99', yf: 'x', g: [] } }), '/api/vod/movies/row?sort=popular');
});

test('names: clean, errors, suggestion', () => {
  assert.equal(S.cleanName('  a \n\t b\x00c '), 'a b c');
  assert.equal(S.cleanName('x'.repeat(60)).length, S.NAME_MAX);
  const list = [{ id: 'a', name: 'Late night' }];
  assert.equal(S.nameErr('   ', list), 'empty');
  assert.equal(S.nameErr('late NIGHT', list), 'exists');
  assert.equal(S.nameErr('late night', list, 'a'), ''); // renaming itself
  assert.equal(S.nameErr('y'.repeat(60), list), 'long');
  const full = Array.from({ length: S.MAX }, (_, i) => ({ id: 'r' + i, name: 'n' + i }));
  assert.equal(S.nameErr('new', full), 'limit');
  assert.equal(S.nameErr('n1x', full, 'r1'), ''); // rename at the cap is fine
  assert.equal(S.suggestName(F({ g: ['Action'], yf: '1990', yt: '1999', r: '7' }), 'movie', tr), 'Action · 1990–1999 · 7★+ movies');
  assert.equal(S.suggestName(F(), 'series', tr), 'Most popular series');
  assert.equal(S.suggestName(F({ ws: 'unwatched', coll: true }), 'movie', tr), 'Unwatched · in a collection movies');
  assert.ok(S.suggestName(F({ q: 'x'.repeat(90) }), 'movie', tr).length <= S.NAME_MAX);
});

test('list ops: add (cap), rename, delete, toggle, move; unchanged = same array', () => {
  let l = [];
  l = S.addRow(l, ' First ', 'movie', F({ g: ['Action'] }), 'a1');
  l = S.addRow(l, 'Second', 'series', F(), 'b2');
  assert.deepEqual(l[0], { id: 'a1', name: 'First', kind: 'movie', on: true, f: { sort: 'popular', g: ['Action'] } });
  assert.equal(S.addRow(l, '', 'movie', F()), l);
  assert.equal(S.addRow(l, 'x', 'music', F()), l);
  const id = S.newId(l, () => 0.5);
  assert.match(id, /^[a-z0-9]{8}$/);
  let full = l;
  for (let i = 0; i < 20; i++) full = S.addRow(full, 'r' + i, 'movie', F());
  assert.equal(full.length, S.MAX);
  assert.equal(new Set(full.map((r) => r.id)).size, S.MAX);
  assert.equal(S.renameRow(l, 'a1', 'First'), l);
  assert.equal(S.renameRow(l, 'zz', 'x'), l);
  assert.equal(S.renameRow(l, 'a1', 'Renamed')[0].name, 'Renamed');
  assert.deepEqual(S.moveRow(l, 'b2', -1).map((r) => r.id), ['b2', 'a1']);
  assert.equal(S.moveRow(l, 'a1', -1), l);
  assert.equal(S.moveRow(l, 'b2', 1), l);
  const off = S.toggleRow(l, 'a1');
  assert.equal(off[0].on, false);
  assert.deepEqual(S.shown(off).map((r) => r.id), ['b2']);
  assert.equal(S.toggleRow(off, 'a1')[0].on, true);
  assert.deepEqual(S.removeRow(l, 'a1').map((r) => r.id), ['b2']);
  assert.equal(S.removeRow(l, 'nope'), l);
  assert.deepEqual(S.shown(null), []);
  assert.deepEqual(S.shown([{ id: 'x', kind: 'bad' }, { id: 'y', kind: 'movie' }]).map((r) => r.id), ['y']);
});

test('auto layout box: added once to a custom layout, never after the user removed it', () => {
  assert.deepEqual(withAuto(['hero', 'continue', 'new'], ['smart']), ['hero', 'continue', 'smart', 'new']);
  assert.deepEqual(withAuto(['hero', 'new'], ['smart']), ['hero', 'smart', 'new']);
  assert.deepEqual(withAuto(['new'], ['smart']), ['smart', 'new']);
  const o = ['smart', 'hero'];
  assert.equal(withAuto(o, ['smart']), o);
  assert.deepEqual(withAuto(['hero'], ['smart'], ['smart']), ['hero']);
  const b = src('./boxes.svelte.js');
  assert.match(b, /order: this\.#auto\(uniq\(l\.order, this\.ok\)\)/); // saved copies too: no false "unsaved"
  assert.match(b, /removeBox\(id\) \{\n    this\.#setNoauto\(id, true\);/);
  assert.match(src('./Dashboard.svelte'), /tab: 'catalog', auto: CAT_AUTO/);
  const cb = src('./catboxes.js');
  assert.match(cb, /CAT_DEFAULTS = \['hero', 'continue', 'smart',/);
  assert.match(cb, /export const CAT_AUTO = \['smart'(, 'trakt')?\]/); // dev116 adds the Trakt row
});

test('wiring: Refine save, home box, lazy row, Settings', () => {
  const m = src('./Movies.svelte');
  assert.match(m, /const api = \(\) => filterApi\(f\)/);
  assert.match(m, /return parseFilter\(new URLSearchParams\(location\.hash\.slice\(i \+ 1\)\), dsort, movies\)/);
  assert.match(m, /onsaverow=\{openSave\}/);
  assert.match(m, /lazy\(import\('\.\/SmartName\.svelte'\), 'smart'\)/);
  const vm = src('./VodMenu.svelte');
  assert.match(vm, /\{#if onsaverow && idx\}/);
  const dc = src('./DashCatalog.svelte');
  assert.match(dc, /\{@const sr = smartShown\(smartRows\(\)\)\}/);
  assert.match(dc, /class:shelf-void=\{!sr\.length\}/); // zero rows: nothing fetched, box hidden
  const sr = src('./SmartRow.svelte');
  assert.match(sr, /rootMargin: '800px'/);
  assert.match(sr, /whenIdle\(\(\) =>/); // after first paint
  assert.match(sr, /gone = !it\.length/); // empty row hides
  const sn = src('./SmartName.svelte');
  assert.match(sn, /role="dialog" aria-modal="true"/);
  assert.match(sn, /TV \? dlg\?\.querySelector\('\.pri'\)/); // TV: OK saves the suggested name
  const ss = src('./SmartSettings.svelte');
  for (const re of [/data-sgrab=\{r\.id\}/, /grabKey\(e\.key\)/, /role="switch" aria-checked=\{r\.on\}/, /deleteSmart\(id\)/, /href=\{rowHref\(r\)\}/, /aria-disabled=\{i === list\.length - 1\}/])
    assert.match(ss, re);
  assert.match(src('./Settings.svelte'), /lazy\(import\('\.\/SmartSettings\.svelte'\), 'smart', 'vodfilter'\)/);
  const en = JSON.parse(src('./locales/en.json'));
  for (const k of ['save', 'title', 'hint', 'name', 'saveBtn', 'saved', 'movies', 'series', 'inColl']) assert.ok(en.smart[k], k);
  for (const k of ['empty', 'long', 'exists', 'limit', 'error']) assert.ok(en.smart.err[k], k);
  assert.ok(en.catalog.box.smart && en.catalog.box.smartNone);
});
