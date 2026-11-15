// node --test frontend/src/mvnav.test.js
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { FULL, rectsFor, ranks, placeTiles, neighbor, swapTiles, toEnd, freeTile, audioAfter, backStep, validOrder, pickKey, pickReady } from './mvnav.js';

const in01 = (r) => r.x >= 0 && r.y >= 0 && r.x + r.w <= 1 + 1e-9 && r.y + r.h <= 1 + 1e-9;
const overlap = (a, b) => a.x < b.x + b.w - 1e-9 && b.x < a.x + a.w - 1e-9 && a.y < b.y + b.h - 1e-9 && b.y < a.y + a.h - 1e-9;

test('layout follows the tile count, every rect inside the box, 16:9, no overlap', () => {
  for (const n of [1, 2, 3, 4])
    for (const hero of [false, true]) {
      const rs = rectsFor(n, hero);
      assert.equal(rs.length, n);
      rs.forEach((r) => {
        assert.ok(in01(r), `n=${n} inside`);
        assert.ok(Math.abs(r.w - r.h) < 1e-9, `n=${n} 16:9 (equal fractions of a 16:9 box)`);
      });
      for (let i = 0; i < n; i++) for (let j = i + 1; j < n; j++) assert.ok(!overlap(rs[i], rs[j]), `n=${n} ${i}/${j}`);
    }
  assert.deepEqual(rectsFor(1), [FULL]);
  const three = rectsFor(3);
  assert.ok(three[0].w > three[1].w && three[1].w === three[2].w); // big + 2
  assert.equal(three[1].x, three[2].x); // stacked on the right
  assert.ok(rectsFor(2, true)[0].w > rectsFor(2, true)[1].w); // spotlight hero
  assert.equal(rectsFor(4, true)[0].w, 0.75);
});

test('ranks: filled tiles in order, spotlight first', () => {
  assert.deepEqual(ranks([0, 1, 2, 3], [true, false, true, true]), [0, 2, 3]);
  assert.deepEqual(ranks([3, 0, 1, 2], [true, true, false, true]), [3, 0, 1]);
  assert.deepEqual(ranks([0, 1, 2, 3], [true, true, true, false], 2), [2, 0, 1]);
  assert.deepEqual(ranks([0, 1, 2, 3], [true, true, false, false], 2), [0, 1]); // empty spot ignored
});

test('placeTiles: holes stay empty, positions by rank, solo hides the rest', () => {
  const f = [true, false, true, false];
  const p = placeTiles([0, 1, 2, 3], f);
  assert.equal(p[1], null);
  assert.equal(p[3], null);
  assert.deepEqual(p[0], rectsFor(2)[0]);
  assert.deepEqual(p[2], rectsFor(2)[1]);
  const s = placeTiles([0, 1, 2, 3], [true, true, true, false], -1, 1);
  assert.deepEqual(s[1], FULL);
  assert.ok(s[0].off && s[2].off);
  assert.equal(s[3], null);
  const h = placeTiles([0, 1, 2, 3], [true, true, true, true], 3);
  assert.equal(h[3].w, 0.75);
  assert.equal(placeTiles([0, 1, 2, 3], [true, true, false, false], -1, 3)[0].off, undefined); // solo on an empty tile: no-op
});

test('neighbor: 2x2 grid', () => {
  const r = rectsFor(4);
  assert.equal(neighbor(r, 0, 'right'), 1);
  assert.equal(neighbor(r, 0, 'down'), 2);
  assert.equal(neighbor(r, 3, 'up'), 1);
  assert.equal(neighbor(r, 3, 'left'), 2);
  assert.equal(neighbor(r, 0, 'left'), -1);
  assert.equal(neighbor(r, 0, 'up'), -1);
  assert.equal(neighbor(r, 1, 'right'), -1);
});

test('neighbor: big + 2 and spotlight layouts', () => {
  const r = rectsFor(3);
  assert.equal(neighbor(r, 0, 'right'), 1); // tie: the top one
  assert.equal(neighbor(r, 1, 'down'), 2);
  assert.equal(neighbor(r, 2, 'left'), 0);
  assert.equal(neighbor(r, 2, 'up'), 1);
  assert.equal(neighbor(r, 0, 'down'), -1);
  const h = rectsFor(4, true);
  assert.equal(neighbor(h, 0, 'right'), 2); // tie on overlap: the closest centre (middle)
  assert.equal(neighbor(h, 3, 'up'), 2);
  assert.equal(neighbor(h, 2, 'left'), 0);
  const two = rectsFor(2);
  assert.equal(neighbor(two, 0, 'right'), 1);
  assert.equal(neighbor(two, 0, 'down'), -1);
});

test('neighbor: holes, off and empty tiles are skipped', () => {
  const p = placeTiles([0, 1, 2, 3], [true, false, true, true]); // 3 tiles: 0 big, 2 top right, 3 bottom right
  assert.equal(neighbor(p, 0, 'right'), 2);
  assert.equal(neighbor(p, 3, 'up'), 2);
  assert.equal(neighbor(p, 1, 'right'), -1); // from an empty tile
  const s = placeTiles([0, 1, 2, 3], [true, true, false, false], -1, 0);
  assert.equal(neighbor(s, 0, 'right'), -1); // solo: the others are off
});

test('swapTiles: positions trade, the hero spot follows', () => {
  assert.deepEqual(swapTiles([0, 1, 2, 3], -1, 0, 2), { order: [2, 1, 0, 3], spot: -1 });
  assert.deepEqual(swapTiles([0, 1, 2, 3], 0, 0, 1), { order: [1, 0, 2, 3], spot: 1 });
  assert.deepEqual(swapTiles([0, 1, 2, 3], 1, 0, 1).spot, 0);
  assert.deepEqual(swapTiles([0, 1, 2, 3], 3, 0, 1).spot, 3);
  assert.deepEqual(swapTiles([0, 1, 2, 3], -1, 1, 1), { order: [0, 1, 2, 3], spot: -1 });
  // the swapped tile lands where the other was drawn
  const f = [true, true, true, false];
  const before = placeTiles([0, 1, 2, 3], f);
  const { order } = swapTiles([0, 1, 2, 3], -1, 0, 2);
  assert.deepEqual(placeTiles(order, f)[0], before[2]);
});

test('toEnd, freeTile, audioAfter', () => {
  assert.deepEqual(toEnd([0, 1, 2, 3], 1), [0, 2, 3, 1]);
  assert.equal(freeTile([true, false, true, false], 4), 1);
  assert.equal(freeTile([true, true, false, false], 2), -1); // cap 2
  assert.equal(freeTile([true, true, true, true], 4), -1);
  assert.equal(audioAfter([0, 2, 3, 1], [true, true, true, true], 1), 3); // newest left
  assert.equal(audioAfter([0, 1, 2, 3], [true, false, false, false], 0), -1);
});

test('backStep: dialog, move, solo, then leave', () => {
  assert.equal(backStep({ dlg: true, move: true, solo: true }), 'dlg');
  assert.equal(backStep({ move: true, solo: true }), 'move');
  assert.equal(backStep({ solo: true }), 'solo');
  assert.equal(backStep({}), 'leave');
  assert.equal(backStep(), 'leave');
});

test('validOrder', () => {
  assert.deepEqual(validOrder([2, 0, 3, 1]), [2, 0, 3, 1]);
  assert.deepEqual(validOrder([0, 0, 1, 2]), [0, 1, 2, 3]);
  assert.deepEqual(validOrder(null), [0, 1, 2, 3]);
  assert.deepEqual(validOrder([0, 1]), [0, 1, 2, 3]);
});

test('mvnav stays out of the main bundle', () => {
  for (const f of ['main.js', 'App.svelte', 'Player.svelte', 'Guide.svelte', 'player.svelte.js'])
    assert.ok(!/from '\.\/mvnav\.js'/.test(readFileSync(new URL(f, import.meta.url), 'utf8')), f);
});

test('pickKey / pickReady: banner reach and media Play in pick mode', () => {
  assert.equal(pickReady(false, 2), true);
  assert.equal(pickReady(false, 1), false);
  assert.equal(pickReady(true, 3), false);
  assert.equal(pickKey('MediaPlayPause', { n: 2 }), 'play');
  assert.equal(pickKey('MediaPlay', { n: 3 }), 'play');
  assert.equal(pickKey('MediaPlayPause', { n: 1 }), null);
  assert.equal(pickKey('MediaPlayPause', { change: true, n: 2 }), null);
  assert.equal(pickKey('ArrowUp', { where: 'grid' }), 'banner');
  assert.equal(pickKey('ArrowUp', { change: true, where: 'grid' }), 'banner');
  assert.equal(pickKey('ArrowDown', { where: 'filters' }), 'banner');
  assert.equal(pickKey('ArrowDown', { where: 'banner' }), 'grid');
  assert.equal(pickKey('ArrowUp', { where: 'banner' }), null);
  assert.equal(pickKey('ArrowUp', { where: 'filters' }), null);
  assert.equal(pickKey('ArrowLeft', { where: 'grid' }), null);
  assert.equal(pickKey('Enter', { n: 4, where: 'banner' }), null);
});
