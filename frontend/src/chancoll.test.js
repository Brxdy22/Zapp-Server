// node --test frontend/src/chancoll.test.js
// dev59 named channel collections: pure pill / filter logic (chancoll.js) + source checks of the guide, TV group
// picker, hold-OK menu, name dialog and Settings wiring (Svelte files are not importable here).
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { COLL, collKey, isColl, collSets, groupOk, collItems, memberOf, nameErr, cleanName, moved, toggled, suggestions } from './chancoll.js';

const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');
const C = [
  { id: 1, name: 'Sports', uuids: ['a', 'b'], gone: 0 },
  { id: 4, name: 'News', uuids: [], gone: 2 },
];

test('keys and sets: one Set per collection, filter = Set lookup', () => {
  assert.equal(collKey(4), 'c:4');
  assert.equal(COLL, 'c:');
  assert.ok(isColl('c:1'));
  for (const g of [null, 'fav', 12, 'x']) assert.equal(isColl(g), false);
  const m = collSets(C);
  assert.equal(m.size, 2);
  assert.ok(m.get('c:1').has('b'));
  assert.equal(m.get('c:4').size, 0);
  assert.equal(collSets(null).size, 0);
});

test('a deleted collection falls back to All; groups / favourites untouched; not yet loaded keeps it', () => {
  const m = collSets(C);
  assert.equal(groupOk('c:1', m), 'c:1');
  assert.equal(groupOk('c:9', m), null);
  assert.equal(groupOk('c:9', m, false), 'c:9');
  assert.equal(groupOk(12, m), 12);
  assert.equal(groupOk('fav', m), 'fav');
  assert.equal(groupOk(null, m), null);
});

test('pills and sub menu', () => {
  assert.deepEqual(collItems(C), [
    { id: 'c:1', name: 'Sports', coll: true },
    { id: 'c:4', name: 'News', coll: true },
  ]);
  assert.deepEqual(memberOf(C, 'b'), [
    { id: 1, name: 'Sports', on: true },
    { id: 4, name: 'News', on: false },
  ]);
  assert.deepEqual(memberOf(C, undefined).map((x) => x.on), [false, false]);
});

test('names: like the server (trim, folded spaces, 32 chars, unique ignoring case)', () => {
  assert.equal(nameErr('  ', C), 'empty');
  assert.equal(nameErr('x'.repeat(33), C), 'long');
  assert.equal(nameErr(' sports ', C), 'exists');
  assert.equal(nameErr('SPORTS', C, 1), ''); // renaming itself
  assert.equal(nameErr('Movies', C), '');
  assert.equal(cleanName('  My   mix '), 'My mix');
  assert.deepEqual(suggestions(['Sports', 'Kids'], C), ['Kids']);
});

test('move and toggle return new arrays only on change', () => {
  assert.deepEqual(moved(C, 4, -1).map((c) => c.id), [4, 1]);
  assert.equal(moved(C, 1, -1), C);
  assert.equal(moved(C, 4, 1), C);
  const t1 = toggled(C, 4, 'z', true);
  assert.deepEqual(t1[1].uuids, ['z']);
  assert.equal(t1[0], C[0]); // untouched collection: same object
  assert.deepEqual(toggled(C, 1, 'a', false)[0].uuids, ['b']);
  assert.equal(toggled(C, 1, 'a', true)[0], C[0]); // already in
});

const guide = src('./Guide.svelte');
test('guide: collection filter is an in-memory Set (no request), pills after Favourites, TV picker too', () => {
  assert.match(guide, /const collMap = \$derived\(collSets\(D\.colls\)\)/);
  assert.match(guide, /isColl\(g\) \? !!collMap\.get\(g\)\?\.has\(c\.uuid\)/);
  assert.match(guide, /groupOk\(group, collMap, D\.collsOk\)/);
  assert.doesNotMatch(guide, /fetch\('\/api\/chancolls/); // all requests live in data.svelte.js
  const chips = guide.slice(guide.indexOf('<div class="chips"'));
  assert.ok(chips.indexOf("tt('guide.favs')") < chips.indexOf('{#each D.colls as c'));
  assert.ok(chips.indexOf('{#each D.colls as c') < chips.indexOf('{#each chipSet.chips'));
  const items = guide.slice(guide.indexOf('const groupItems'), guide.indexOf('const playingRow'));
  assert.ok(items.indexOf("id: FAV") < items.indexOf('...collItems(D.colls)'));
  assert.ok(items.indexOf('...collItems(D.colls)') < items.indexOf('chipSet.chips'));
  assert.match(guide, /isColl\(gsel\) \? tt\('guide\.empty\.coll'\)/);
});

test('guide: hold-OK / right-click menu has Collections, sub menu toggles and offers New (lazy dialog)', () => {
  assert.match(guide, /if \(ch\.uuid\) items\.push\(\{ label: tt\('guide\.coll\.menu'\), run: \(\) => collActs\(ch, anchor\) \}\)/);
  assert.match(guide, /const done = collSet\(c\.id, ch\.uuid, !c\.on\);/);
  assert.match(guide, /if \(c\.on && gsel === `c:\$\{c\.id\}`\) \{\s*if \(TV\) queueMicrotask\(\(\) => gridEl\?\.focus/); // row leaves: grid keeps focus
  assert.match(guide, /openActs\(anchor\?\.isConnected \? anchor : gridEl, items, TV \? gridEl : null\)/);
  assert.match(guide, /lazy\(import\('\.\/CollName\.svelte'\), 'chancoll'\)/);
});

test('TV group picker marks collections; ActMenu scrolls a long list', () => {
  assert.match(src('./GroupPick.svelte'), /\{#if g\.coll\}<svg class="cm"/);
  const am = src('./ActMenu.svelte');
  assert.match(am, /max-height: calc\(100vh - 16px\)/);
  assert.match(am, /overflow-y: auto/);
});

test('name dialog: TV focus on a suggestion (no keyboard pop), Back closes, no disabled buttons', () => {
  const d = src('./CollName.svelte');
  assert.match(d, /\(\(TV && dlg\?\.querySelector\('\.sug button'\)\) \|\| dlg\?\.querySelector\('input'\)\)/);
  assert.match(d, /if \(e\.key === 'Escape'\) \{\s*e\.preventDefault\(\);/);
  assert.match(d, /aria-modal="true"/);
  assert.doesNotMatch(d, /\sdisabled=/);
});

test('settings: lazy section with its strings, focus kept when rows move or leave', () => {
  assert.match(src('./Settings.svelte'), /lazy\(import\('\.\/ChanCollSettings\.svelte'\), 'chancoll'\)/);
  const s = src('./ChanCollSettings.svelte');
  assert.match(s, /focus\(`\[data-mv="\$\{id\}:\$\{dir\}"\]`\)/);
  assert.match(s, /focus\('\.add'\)/);
  assert.doesNotMatch(s, /aria-disabled=\{i === 0\}[^>]*\sdisabled=/);
  assert.match(src('./StateIO.svelte'), /'layouts', 'collections'\]/);
});

test('data: collections load once with the page (parallel), again after a Dispatcharr change or unhide', () => {
  const d = src('./data.svelte.js');
  const ld = d.slice(d.indexOf('export function loadData'), d.indexOf('/** The profile'));
  assert.match(ld, /loadColls\(\);/);
  assert.match(d, /export const reloadChannels = \(\) => \(loadColls\(\), loadChannels/);
  assert.match(d, /loadColls\(\); \/\/ a channel back on Dispatcharr/);
});
