// node --test frontend/src/coll.test.js
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { collHref, collUrl, collRoute, collTiles, nextPart, getColl } from './coll.js';
import { pick, isRoot, backItems } from './tvnav-core.js';

const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');
const P = [
  { kind: 'movie', id: 2, tmdb: 101, name: 'A' },
  { kind: 'movie', id: 1, tmdb: 102, name: 'B', w: 1 },
  { kind: 'movie', id: 4, tmdb: 103, name: 'C' },
];

test('links carry key and raw name; route reads them back', () => {
  const c = { key: 'star-wars-collection', name: 'Star Wars Collection' };
  assert.equal(collHref(c), '#/collection/star-wars-collection?n=Star%20Wars%20Collection');
  assert.deepEqual(collRoute(collHref(c)), { key: 'star-wars-collection', name: 'Star Wars Collection' });
  assert.deepEqual(collRoute('#/collection/a%2Fb'), { key: 'a/b', name: '' });
  assert.deepEqual(collRoute('#/collection/%E0%A4%A'), { key: '%E0%A4%A', name: '' }); // bad escape: raw
  assert.equal(collUrl('k', 'N & M'), '/api/vod/collection?key=k&name=N+%26+M');
  assert.equal(collUrl('', 'N'), '/api/vod/collection?name=N');
  assert.equal(collUrl('', ''), '');
});

test('current part marked by id or provider copy (TMDB id)', () => {
  assert.deepEqual(collTiles(P, 1).map((p) => !!p.cur), [false, true, false]);
  assert.deepEqual(collTiles(P, 99, 103).map((p) => !!p.cur), [false, false, true]); // copy of part 4 open
  assert.equal(collTiles(P, 99)[0], P[0]); // untouched parts keep their object
});

test('watched dimmed: server flag, client marks win for their own id', () => {
  assert.deepEqual(collTiles(P).map((p) => !!p.dim), [false, true, false]); // marks not loaded: server w
  const pl = { 2: [1, 0, 0], 1: [0.4, 0, 300] };
  assert.deepEqual(collTiles(P, null, null, pl).map((p) => !!p.dim), [true, false, false]); // just watched / unwatched
  assert.deepEqual(collTiles(P, null, null, {}).map((p) => !!p.dim), [false, true, false]); // copy finished: server knows
  assert.equal(nextPart(collTiles(P, null, null, pl)).id, 1);
  assert.equal(nextPart(collTiles(P.map((p) => ({ ...p, w: 1 })))).id, 2); // all watched: the first
  assert.equal(nextPart([]), null);
});

test('client cache: shared in flight, 404 -> null, failure refetches', async () => {
  let n = 0;
  const f = async (u) => (n++, u.includes('gone') ? { status: 404, ok: false } : u.includes('bad') ? { status: 500, ok: false } : { status: 200, ok: true, json: async () => ({ u }) });
  const a = getColl('/api/vod/collection?key=x', f);
  assert.equal(a, getColl('/api/vod/collection?key=x', f));
  assert.deepEqual(await a, { u: '/api/vod/collection?key=x' });
  assert.equal(await getColl('/api/vod/collection?key=gone', f), null);
  await assert.rejects(getColl('/api/vod/collection?key=bad', f));
  await new Promise((r) => setTimeout(r, 0));
  await assert.rejects(getColl('/api/vod/collection?key=bad', f));
  assert.equal(n, 4);
  assert.equal(await getColl('', f), null);
});

// title page hero: facts line, collection chip under it, then the buttons row (tvnav pick geometry)
const R = (left, top, w, h) => ({ left, top, right: left + w, bottom: top + h });
test('TV: D-pad reaches the chip from the buttons and goes back down', () => {
  const chip = R(240, 300, 220, 28);
  const genre = R(240, 340, 90, 24);
  const play = R(240, 384, 140, 44);
  const later = R(390, 384, 120, 44);
  const cands = [chip, genre, play, later];
  assert.equal(pick(genre, cands, 'up'), 0); // up from the category chips: the collection chip
  assert.equal(pick(chip, cands, 'down'), 1);
  assert.equal(pick(later, [chip, play, later], 'up'), 0); // no genres: Play row -> chip
  assert.equal(pick(chip, [chip, play, later], 'down'), 1); // and back down to Play
});

test('TV: the collection row is a nav list like More like this; chip + row wired on the title page', () => {
  const ti = src('./Title.svelte');
  assert.match(ti, /class="collchip" href=\{collHref\(dc\)\}/);
  assert.match(ti, /whenIdle\(\(\) =>\s*getColl\(/); // lazy, like similar
  const at = ti.indexOf("title={t('coll.row')}");
  assert.ok(at > 0 && at < ti.indexOf("title={t('similar.title')}")); // above More like this
  const sh = src('./Shelf.svelte');
  assert.match(sh, /class="scroller"\s+data-nav-list/); // tiles = one D-pad list (tvnav)
  assert.match(sh, /class:cur=\{c\.cur\} class:dim=\{c\.dim\}/);
  assert.match(sh, /if \(items \|\| wait \|\| !root\) return;/); // waiting row never fetches a shelf
});

test('TV Back from the collection page: a history step (not a rail page), hold menu offers Dashboard', () => {
  assert.equal(isRoot('#/collection/star-wars-collection?n=Star%20Wars'), false);
  assert.deepEqual(backItems('#/collection/x', false), ['reload', 'dash', 'cancel']);
  // back(): history back when the previous page was a collection (title opened from it) or a title (page opened from the chip)
  assert.match(src('./vod.svelte.js'), /movies\|series\|vod\|myzapp\|dashboard\|live\|collection/);
  assert.match(src('./Collection.svelte'), /onclick=\{\(\) => back\('#\/movies'\)\}/);
  assert.match(src('./App.svelte'), /route\.page === 'collection'/);
});
