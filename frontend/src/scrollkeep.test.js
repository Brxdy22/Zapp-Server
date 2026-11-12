// node --test frontend/src/scrollkeep.test.js
import test from 'node:test';
import assert from 'node:assert/strict';
import { pathOf, at, sigOf } from './scrollkeep.js';

// Tiny fake DOM: enough for parentElement / children / class
function el(tag, cls, kids = []) {
  const n = { tagName: tag, children: kids, parentElement: null, getAttribute: (a) => (a === 'class' ? cls : null) };
  for (const k of kids) k.parentElement = n;
  return n;
}

test('path round trip finds the same element', () => {
  const shelf = el('DIV', 'row svelte-x');
  const root = el('MAIN', '', [el('DIV', 'dash', [el('NAV', 'subtabs'), el('SECTION', 's', [el('DIV', 'a'), shelf])])]);
  const p = pathOf(root, shelf);
  assert.deepEqual(p, [0, 1, 1]);
  assert.equal(at(root, p), shelf);
  assert.equal(sigOf(shelf), 'DIV.row');
});

test('missing path and outside element give null', () => {
  const root = el('MAIN', '', [el('DIV', 'dash')]);
  assert.equal(at(root, [0, 3]), null);
  assert.equal(pathOf(root, el('DIV', 'loose')), null);
});
