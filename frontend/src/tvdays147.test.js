import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const css = readFileSync(new URL('./tv.css', import.meta.url), 'utf8');

test('dev147: day pills ring by inset box-shadow on :focus, no outline', () => {
  const m = css.match(/html\.tv \.guide \.days \.chip\.day:focus \{([^}]*)\}/);
  assert.ok(m, 'rule exists');
  assert.match(m[1], /outline:\s*none\s*!important/);
  assert.match(m[1], /box-shadow:\s*inset 0 0 0 3px #fff,\s*inset 0 0 0 5px #000\s*!important/);
});

test('dev147: days row keeps room (padding + negative margin)', () => {
  assert.match(css, /html\.tv \.guide \.days \{\s*padding: 8px;\s*margin: -8px;/);
});
