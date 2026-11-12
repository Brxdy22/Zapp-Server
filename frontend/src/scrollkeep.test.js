// node --test frontend/src/scrollkeep.test.js
import test from 'node:test';
import assert from 'node:assert/strict';
import { pathOf, at, sigOf, step } from './scrollkeep.js';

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

// Fake scroller: browser-like clamping of scrollTop / scrollLeft
function sc(h, w = 500) {
  let t = 0, l = 0;
  return {
    scrollHeight: h, clientHeight: 800, scrollWidth: w, clientWidth: 500,
    get scrollTop() { return t; },
    set scrollTop(v) { t = Math.max(0, Math.min(v, this.scrollHeight - this.clientHeight)); },
    get scrollLeft() { return l; },
    set scrollLeft(v) { l = Math.max(0, Math.min(v, this.scrollWidth - this.clientWidth)); },
  };
}

test('tall enough content: put back at once', () => {
  const el = sc(10000);
  assert.equal(step({ top: 3000, left: 0, h: -1 }, el, false), 'done');
  assert.equal(el.scrollTop, 3000);
});

test('paged list: held at its end while it grows, then put back', () => {
  const el = sc(2000);
  const s = { top: 5000, left: 0, h: -1 };
  assert.equal(step(s, el, false), 'wait');
  assert.equal(el.scrollTop, 1200); // end in view: the next page loads
  assert.equal(step(s, el, false), 'wait'); // no growth yet
  el.scrollHeight = 4000;
  assert.equal(step(s, el, false), 'grew'); // still loading: wait longer
  assert.equal(el.scrollTop, 3200);
  el.scrollHeight = 7000;
  assert.equal(step(s, el, false), 'done');
  assert.equal(el.scrollTop, 5000);
});

test('last try clamps to what is there', () => {
  const el = sc(2000);
  assert.equal(step({ top: 5000, left: 0, h: -1 }, el, true), 'done');
  assert.equal(el.scrollTop, 1200);
});
