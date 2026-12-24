import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const css = readFileSync(new URL('./tv.css', import.meta.url), 'utf8');

test('1.3.3.1: focused day pill turns solid white with dark text on :focus (selected one too)', () => {
  const m = css.match(/html\.tv \.guide \.days \.chip\.day:focus,\s*html\.tv \.guide \.days \.chip\.day\.on:focus \{([^}]*)\}/);
  assert.ok(m, 'rule exists');
  assert.match(m[1], /outline:\s*none\s*!important/);
  assert.match(m[1], /background:\s*#fff\s*!important/);
  assert.match(m[1], /color:\s*#000\s*!important/);
  assert.match(m[1], /opacity:\s*1\s*!important/);
});

test('dev147: days row keeps room (padding + negative margin)', () => {
  assert.match(css, /html\.tv \.guide \.days \{\s*padding: 8px;\s*margin: -8px;/);
});
