// node --test frontend/src/chanlist.test.js (dev109: TV channel list over full-screen video)
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  FAV, REC, VIS, IDLE_MS, CL, groupItems, listCtx, listOf, indexOfCh, startGroup, stepGroup, moveBy, viewTop, windowRows, numIndex, keyAct, okAct, progOf, idleTimer,
} from './chanlist.js';
import { backAct, numKey } from './tvnav-core.js';

const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');

const groups = [
  { id: 1, name: 'News' },
  { id: 2, name: 'SPORTS' },
  { id: 3, name: 'Sports' }, // merged into chip 2
];
const channels = Array.from({ length: 40 }, (_, i) => ({ id: 100 + i, uuid: `u${i}`, number: i + 1, name: `Ch ${i + 1}`, group_id: (i % 3) + 1 }));
const colls = [{ id: 7, name: 'Mine', uuids: ['u0', 'u5', 'u39'] }];
const L = { all: 'All', favs: 'Favourites', recent: 'Recent' };
const ctx = listCtx(channels, groups, [101, 103], colls, [{ id: 139 }, { id: 999 }, { id: 100 }]);

test('group entries: All, Favourites, Recent, collections, merged chips', () => {
  const it = groupItems(groups, colls, L);
  assert.deepEqual(it.map((x) => x.id), [null, FAV, REC, 'c:7', 1, 2]);
  assert.equal(it[3].coll, true);
});

test('group entries: Teamarr groups after the built-ins, before the normal groups', () => {
  const g = [{ id: 1, name: 'News' }, { id: 5, name: 'NBA', ta: true }, { id: 6, name: 'NFL', ta: true }];
  assert.deepEqual(groupItems(g, colls, L).map((x) => x.id), [null, FAV, REC, 'c:7', 5, 6, 1]);
});

test('listOf filters like the guide chips; Recent newest first, gone ones dropped', () => {
  assert.equal(listOf(null, ctx).length, 40);
  assert.deepEqual(listOf(FAV, ctx).map((c) => c.id), [101, 103]);
  assert.deepEqual(listOf(REC, ctx).map((c) => c.id), [139, 100]);
  assert.deepEqual(listOf('c:7', ctx).map((c) => c.id), [100, 105, 139]);
  assert.deepEqual(listOf('c:99', ctx), []);
  // chip 2 holds groups 2 and 3
  assert.equal(listOf(2, ctx).length, channels.filter((c) => c.group_id !== 1).length);
  assert.ok(listOf(1, ctx).every((c) => c.group_id === 1));
});

test('index of the playing channel and start group', () => {
  const it = groupItems(groups, colls, L);
  assert.equal(indexOfCh(listOf(null, ctx), 110), 10);
  assert.equal(indexOfCh(listOf(FAV, ctx), 110), -1);
  assert.equal(indexOfCh([], null), -1);
  assert.equal(startGroup(FAV, it, ctx, 101), FAV);
  assert.equal(startGroup(FAV, it, ctx, 110), null); // not in Favourites: All
  assert.equal(startGroup(undefined, it, ctx, 110), null);
  assert.equal(startGroup('c:42', it, ctx, 100), null); // gone collection
});

test('group switching wraps both ways', () => {
  const it = groupItems(groups, colls, L);
  assert.equal(stepGroup(it, null, 1), FAV);
  assert.equal(stepGroup(it, null, -1), 2);
  assert.equal(stepGroup(it, 2, 1), null);
  assert.equal(stepGroup([], null, 1), null);
});

test('moves: single press wraps, key repeat / pages clamp', () => {
  assert.equal(moveBy(0, -1, 10, true), 9);
  assert.equal(moveBy(9, 1, 10, true), 0);
  assert.equal(moveBy(0, -1, 10, false), 0);
  assert.equal(moveBy(9, 1, 10, false), 9);
  assert.equal(moveBy(2, 10, 10, true), 9);
  assert.equal(moveBy(0, 1, 0, true), -1);
});

test('window slicing: never more than VIS rows, selection kept on screen', () => {
  const list = listOf(null, ctx);
  assert.equal(windowRows(list, 0, VIS).length, VIS);
  assert.equal(windowRows(list, 35, VIS).length, 5);
  assert.deepEqual(windowRows(list, 3, 2).map((r) => r.i), [3, 4]);
  assert.equal(viewTop(5, 0, VIS, 5), 0); // short list
  assert.equal(viewTop(3, 0, VIS, 40), 0); // inside
  assert.equal(viewTop(VIS - 1, 0, VIS, 40), 1); // bottom edge: one row of margin
  assert.equal(viewTop(0, 10, VIS, 40), 0);
  assert.equal(viewTop(39, 0, VIS, 40), 40 - VIS); // end clamps
  for (let f = 0; f < 40; f++) {
    const t = viewTop(f, 0, VIS, 40);
    assert.ok(f >= t && f < t + VIS);
  }
  assert.ok(VIS <= 15);
});

test('number jump finds the channel by number in the list', () => {
  const list = listOf(null, ctx);
  assert.equal(numIndex(list, '7'), 6);
  assert.equal(numIndex(list, '07'), 6);
  assert.equal(numIndex(list, '99'), -1);
  assert.equal(numIndex(list, ''), -1);
  assert.equal(numIndex(listOf(FAV, ctx), '7'), -1);
});

test('keys: OK tunes (not on repeat), Back closes, arrows, digits, others pass', () => {
  assert.deepEqual(keyAct('Enter'), { a: 'tune' });
  assert.deepEqual(keyAct('Enter', true), { a: 'none' });
  assert.deepEqual(keyAct('Escape'), { a: 'close' });
  assert.deepEqual(keyAct('ArrowDown'), { a: 'move', d: 1, wrap: true });
  assert.deepEqual(keyAct('ArrowDown', true), { a: 'move', d: 1, wrap: false });
  assert.deepEqual(keyAct('ArrowLeft'), { a: 'group', d: -1 });
  assert.deepEqual(keyAct('5'), { a: 'num', d: '5' });
  assert.equal(keyAct('ChannelDown').d, VIS - 1);
  assert.equal(keyAct('MediaPlayPause'), null);
  for (const k of ['0', '9', 'a', 'F1', '10']) assert.equal(keyAct(k)?.a === 'num', !!numKey(k), k); // same digits as tvnum
});

test('OK mapping: full screen single = list, docked = bar, multiview own, bar keeps its button', () => {
  assert.equal(okAct({ full: true }), 'list');
  assert.equal(okAct({ full: false }), 'bar');
  assert.equal(okAct({ full: true, mv: true }), 'mv');
  assert.equal(okAct({ full: true, onBar: true }), 'bar-button');
});

test('progress only while airing', () => {
  assert.equal(progOf({ s: 0, e: 100 }, 25), 0.25);
  assert.equal(progOf({ s: 0, e: 100 }, 100), null);
  assert.equal(progOf({ s: 10, e: 100 }, 5), null);
  assert.equal(progOf(null, 5), null);
});

test('idle timer: closes after IDLE_MS, a key resets it, stop clears', () => {
  const tms = [];
  let fired = 0;
  const set = (fn, ms) => (tms.push({ fn, ms, on: true }), tms.length);
  const clear = (id) => id && (tms[id - 1].on = false);
  const t = idleTimer(() => fired++, IDLE_MS, set, clear);
  t.poke();
  t.poke();
  assert.equal(tms.filter((x) => x.on).length, 1);
  assert.equal(tms.at(-1).ms, 8000);
  tms.at(-1).fn();
  assert.equal(fired, 1);
  t.stop();
  assert.equal(tms.filter((x) => x.on).length, 0);
});

test('Back precedence: an open channel list closes first, before native / stop / top', () => {
  assert.equal(backAct({ list: true, fs: true, plain: true, playing: true, since: 500, dbl: true }), 'list');
  assert.equal(backAct({ list: false, fs: true }), 'native');
  assert.equal(CL.open, false);
  const nav = src('./tvnav.js');
  assert.match(nav, /act === 'list'\) return CL\.close\(\), true/);
  assert.ok(nav.indexOf("act === 'list'") < nav.indexOf("act === 'native'"));
});

test('TV only, windowed, no fetch, TV paint rules', () => {
  const pl = src('./Player.svelte');
  assert.match(pl, /\{#if TV && list && P\.full\}/);
  assert.match(pl, /okAct\(\{ full: P\.full, mv: mvOn, onBar \}\) === 'list'\) return \(openList\(\), true\)/);
  const cl = src('./ChanList.svelte');
  assert.match(cl, /\{#each rows as r/);
  assert.doesNotMatch(cl, /\{#each list /);
  assert.doesNotMatch(cl, /fetch\(/);
  assert.doesNotMatch(cl, /blur|box-shadow|transition|animation/);
  assert.match(cl, /aria-modal="true"/);
  assert.equal(FAV, 'fav');
  assert.match(src('./data.svelte.js'), /export const FAV = 'fav'/);
  // web untouched: the group hooks are TV only (dev110: zap.now is set on the web too, for the audio-only card)
  assert.match(src('./Guide.svelte'), /if \(TV\) \{\n      zap\.group = \(\) => gsel;/);
});
