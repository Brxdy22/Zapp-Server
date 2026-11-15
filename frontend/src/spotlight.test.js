// node --test frontend/src/spotlight.test.js
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { validSpot, toggleSpot, shownSpot, spotAfterLayout, spotAfterClose } from './spotlight.js';

test('valid only for 2 or 4 tiles and an index inside the layout', () => {
  assert.equal(validSpot(0, 1), -1);
  assert.equal(validSpot(1, 2), 1);
  assert.equal(validSpot(2, 2), -1);
  assert.equal(validSpot(3, 4), 3);
  assert.equal(validSpot(-1, 4), -1);
  assert.equal(validSpot('1', 4), -1); // bad saved value
  assert.equal(validSpot(null, 4), -1);
  assert.equal(validSpot(1.5, 4), -1);
});

test('toggle sets, moves and clears', () => {
  assert.equal(toggleSpot(-1, 2, 4), 2);
  assert.equal(toggleSpot(2, 0, 4), 0);
  assert.equal(toggleSpot(0, 0, 4), -1);
  assert.equal(toggleSpot(-1, 0, 1), -1); // single view: nothing to spotlight
});

test('shown only docked, multiview, on a tile with a channel', () => {
  assert.equal(shownSpot(1, 2, true, true), 1);
  assert.equal(shownSpot(1, 2, false, true), -1);
  assert.equal(shownSpot(1, 2, true, false), -1);
  assert.equal(shownSpot(3, 2, true, true), -1);
});

test('layout change and tile close reset sanely', () => {
  assert.equal(spotAfterLayout(1, 2), 1); // 4 -> 2 keeps tile 2
  assert.equal(spotAfterLayout(3, 2), -1); // tile 4 gone
  assert.equal(spotAfterLayout(0, 1), -1); // single view
  assert.equal(spotAfterClose(2, 2), -1);
  assert.equal(spotAfterClose(2, 1), 2);
});

test('spotlight strings live in one en.json section', () => {
  const en = JSON.parse(readFileSync(new URL('./locales/en.json', import.meta.url)));
  for (const k of ['on', 'off', 'key']) assert.equal(typeof en.spotlight?.[k], 'string', k);
  assert.match(en.spotlight.on, /\{n\}/);
});

test('toggle is CSS only: same keyed video per tile, no stream calls', () => {
  // Player.svelte keys the tile #each by index and only flips classes for the
  // spotlight; toggleSpotlight in the store never touches hls / playIn.
  const src = readFileSync(new URL('./player.svelte.js', import.meta.url), 'utf8');
  const fn = src.slice(src.indexOf('export function toggleSpotlight'));
  const body = fn.slice(0, fn.indexOf('\n}\n'));
  assert.ok(body.length > 0);
  assert.doesNotMatch(body, /playIn|stopHls|hls|setActive|applyAudio/);
  const ui = readFileSync(new URL('./Player.svelte', import.meta.url), 'utf8');
  assert.match(ui, /\{#each \[0, 1, 2, 3\] as i \(i\)\}/);
  assert.match(ui, /class:sp=\{i === spot\}/);
});
