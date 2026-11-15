// node --test frontend/src/bbkeys.test.js
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { bbStep } from './bbkeys.js';

test('bbStep: buttons first, then slides', () => {
  assert.equal(bbStep(1, 0, 2, 0, 5), null); // Play -> Info: tvnav
  assert.equal(bbStep(-1, 1, 2, 3, 5), null); // Info -> Play
  assert.deepEqual(bbStep(1, 1, 2, 0, 5), { slide: 1, btn: 'first' });
  assert.deepEqual(bbStep(-1, 0, 2, 3, 5), { slide: 2, btn: 'last' });
});

test('bbStep: edges', () => {
  assert.equal(bbStep(-1, 0, 2, 0, 5), null); // first slide, first button: rail
  assert.deepEqual(bbStep(1, 0, 1, 4, 5), { slide: 0, btn: 'first' }); // wraps
  assert.equal(bbStep(1, 0, 1, 0, 1), null); // one slide
});

test('TV Dashboard wiring', () => {
  const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');
  assert.match(src('./Dashboard.svelte'), /\{#if lay && !TV && /); // no LayoutBar on TV
  assert.match(src('./boxes.svelte.js'), /this\.locked = TV \|\| v;/); // TV always the locked look
  assert.equal((src('./Billboard.svelte').match(/tabindex=\{TV \? -1 : undefined\}/g) || []).length, 4); // pager no D-pad stop
  assert.match(src('./Shelf.svelte'), /onkeydown=\{TV && !grid && !items && !virtual \? tvEnd : undefined\}/); // web: no listener
  assert.match(src('./tvnav.js'), /focus: go/);
});
