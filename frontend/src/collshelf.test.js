// node --test frontend/src/collshelf.test.js
// Collections shelf (Dashboard Catalog row `collections`) + Movies grid "In a collection" chip (dev45).
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { parseColl, collQ } from './vodfilter.js';
import { pick } from './tvnav-core.js';

const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');
const q = (s) => new URLSearchParams(s);

test('layout bar: collections box listed, on by default right after Because you watched', () => {
  const cb = src('./catboxes.js');
  assert.match(cb, /collections: tx\('catalog\.box\.collections', 'catalog\.box\.collectionsDesc', \{ plain: true \}\)/);
  const defs = /CAT_DEFAULTS = \[([^\]]*)\]/.exec(cb)[1];
  const ids = [...defs.matchAll(/'([^']+)'/g)].map((m) => m[1]);
  assert.equal(ids[ids.indexOf('because') + 1], 'collections');
  const en = JSON.parse(src('./locales/en.json'));
  assert.equal(en.catalog.box.collections, 'Collections');
  assert.ok(en.catalog.box.collectionsDesc);
  assert.equal(en.vodfilter.inColl, 'In a collection');
});

test('Dashboard row: server shelf id=collections, first fetch in idle time once near the viewport', () => {
  const dc = src('./DashCatalog.svelte');
  assert.match(dc, /id === 'collections'\}\s*<Shelf id="collections" idle \/>/);
  const sh = src('./Shelf.svelte');
  assert.match(sh, /if \(idle\) stop = whenIdle\(\(\) => !dead && next\(\)\);/);
  assert.match(sh, /stop\?\.\(\);/); // unmount before idle: no fetch
  assert.match(sh, /const hrefOf = \(c\) => c\.href \?\?/); // tile href from the server (collection page link)
  assert.match(sh, /const keyOf = \(c\) => c\.key \?\?/);
});

test('TV: the row is one D-pad list (tvnav), Right at the end waits for the next page', () => {
  const sh = src('./Shelf.svelte');
  assert.match(sh, /class="scroller"\s+data-nav-list/);
  assert.match(sh, /onkeydown=\{TV && !grid && !items && !virtual \? tvEnd : undefined\}/);
  // Down from a Because row tile lands on the Collections row tile below it, Up goes back
  const R = (left, top, w, h) => ({ left, top, right: left + w, bottom: top + h });
  const bec = [R(40, 100, 120, 180), R(170, 100, 120, 180)];
  const col = [R(40, 340, 220, 124), R(270, 340, 220, 124)];
  assert.equal(pick(bec[1], col, 'down'), 0);
  assert.equal(pick(col[1], bec, 'up'), 1);
});

test('In a collection chip: hash + API coll=1, Movies only', () => {
  assert.equal(parseColl(q('coll=1')), true);
  assert.equal(parseColl(q('coll=0')), false);
  assert.equal(parseColl(q('')), false);
  assert.equal(parseColl(q('coll=1'), false), false); // Series tab ignores it
  const p = q('sort=name');
  collQ(p, true);
  assert.equal(p.toString(), 'sort=name&coll=1');
  const p2 = q('');
  collQ(p2, false);
  assert.equal(p2.toString(), '');
  const mv = src('./Movies.svelte');
  const vf = src('./vodfilter.js'); // dev111: the hash / API builders moved here (shared with smart rows)
  assert.match(vf, /coll: parseColl\(p, movies\)/);
  assert.match(mv, /\{#if movies\}\s*<button class="incoll" class:on=\{f\.coll\}/);
  assert.match(mv, /f\.g\.length \+ \(f\.coll \? 1 : 0\)/); // counts as a filter (Reset clears it)
  assert.equal((vf.match(/collQ\(p, f\.coll\);/g) || []).length, 2); // filterApi() and filterHash()
});
