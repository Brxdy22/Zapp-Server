import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

// dev144: VOD Back full -> mini keeps the native picture (npVer 9) and moves it into the mini box.
const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');
const V = src('./VodPlayer.svelte');

test('VodPlayer imports rectLive / afterPaint / rectScale', () => {
  assert.match(V, /import \{[^}]*rectScale[^}]*\} from '\.\/tv\.js'/);
  assert.match(V, /import \{[^}]*afterPaint[^}]*\} from '\.\/livegate\.js'/);
  assert.match(V, /import \{[^}]*rectLive[^}]*\} from '\.\/livegate\.js'/);
});

test('full -> nv.view(null); mini -> nv.view(rect, scale, w, h, radius)', () => {
  assert.match(V, /if \(full\) return unwatch\(\), nv\.view\(null\)/);
  assert.match(V, /nv\.view\(vel\.getBoundingClientRect\(\), rectScale\(\), innerWidth, innerHeight, TV \? 9 : 6\)/);
});

test('old app (not rectLive) falls back to toWeb on leaving full', () => {
  assert.match(V, /if \(rectLive\(window\.ZappApp\)\) afterPaint\(place\);\s*else if \(!full\) toWeb\(false, 'full'\)/);
});

test('unwatch runs before nv.stop', () => {
  const i = V.indexOf('unwatch();\n');
  const j = V.indexOf('if (nv) nv.stop()');
  assert.ok(i > 0 && j > i);
});

test('mini card is see-through under html.npm with a ring', () => {
  assert.match(V, /:global\(html\.npm\) \.mini \.stage::after/);
  assert.match(V, /box-shadow: 0 0 0 5px var\(--surface\)/);
  assert.match(V, /:global\(html\.npm\) \.mini video/);
});
