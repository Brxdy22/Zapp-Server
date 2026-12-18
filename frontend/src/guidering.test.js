// node --test frontend/src/guidering.test.js
// dev54 guide D-pad: one instant ring (no transition on outline / box-shadow on TV, one ring rule for the
// grid), pinned programme titles only where needed on TV (a sticky title per cell = one composited layer
// each: ~280 layers made every D-pad move slow), one grid move per frame for a held key.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const tv = readFileSync(new URL('./tv.css', import.meta.url), 'utf8');
const guide = readFileSync(new URL('./Guide.svelte', import.meta.url), 'utf8');
const gcss = guide.split('<style>')[1];
const gjs = guide.split('<style>')[0];

test('tv.css: no transition / animation on outline, box-shadow or all', () => {
  for (const m of tv.matchAll(/transition(?:-property)?\s*:\s*([^;]+);/g)) {
    assert.ok(!/outline|box-shadow|\ball\b/.test(m[1]) || /none/.test(m[1]), `transition: ${m[1]}`);
  }
  assert.ok(!/animation\s*:[^;]*(outline|ring)/.test(tv));
});

test('tv.css: one ring rule for the focused grid cell, no transition on it', () => {
  const rings = [...tv.matchAll(/html\.tv \.grid:focus \.sel\s*\{([^}]*)\}/g)];
  assert.equal(rings.length, 1);
  assert.match(rings[0][1], /outline:\s*3px solid var\(--accent\)/);
  assert.match(tv, /html\.tv \.grid \.sel\s*\{\s*transition:\s*none;?\s*\}/);
  assert.match(tv, /html\.tv \.grid:not\(:focus\) \.sel\s*\{\s*outline:\s*none;?\s*\}/);
});

test('Guide.svelte: no transition on the cells, sticky titles only under .stk', () => {
  for (const sel of ['.chanbtn', '.prog', '.chanbtn.sel', '.prog.sel']) {
    const m = gcss.match(new RegExp('\\n  ' + sel.replace(/\./g, '\\.') + '\\s*\\{([^}]*)\\}'));
    assert.ok(m, sel);
    assert.ok(!/transition|animation|will-change/.test(m[1]), `${sel}: ${m[1]}`);
  }
  const base = gcss.match(/\n  \.prog b,\n  \.prog small\s*\{([^}]*)\}/);
  assert.ok(base && !/sticky/.test(base[1]), 'base title rule is not sticky');
  assert.match(gcss, /\.prog\.stk b,\s*\n\s*\.prog\.stk small\s*\{[^}]*position:\s*sticky/);
  assert.match(guide, /class:stk=\{!TV \|\| \(p\.x < sx && p\.x \+ p\.w > sx && i >= vr0 && i <= vr1\)\}/); // dev58: only cells across the left edge
});

test('Guide.svelte: TV held D-pad = one move per frame, info strip debounced, no fetch in onKey', () => {
  const on = gjs.slice(gjs.indexOf('function onKey'), gjs.indexOf("const hide = (e)"));
  assert.match(on, /if \(TV && moving && held && e\.key\.startsWith/); // dev144: held = repeat or Sony 2nd keydown
  assert.match(on, /requestAnimationFrame\(\(\) => \(moving = false\)\)/);
  assert.ok(!/fetch\(|getBoundingClientRect|scrollIntoView/.test(on), 'no network / rect reads per move');
  assert.match(gjs, /setTimeout\(\(\) => \(info = d\), 100\)/);
});
