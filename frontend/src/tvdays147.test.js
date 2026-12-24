import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const css = readFileSync(new URL('./tv.css', import.meta.url), 'utf8');

test('1.3.3.1-dev2: top row, categories and day pills share one white ring + scale rule', () => {
  const m = css.match(/html\.tv \.guide \.filters :is\(button, input\):focus-visible,\s*html\.tv \.guide \.chips \.chip:focus-visible,\s*html\.tv \.guide \.days \.chip\.day:focus-visible,[^{]*\{([^}]*)\}/);
  assert.ok(m, 'shared rule');
  assert.match(m[1], /outline:\s*3px solid #fff\s*!important/);
  assert.match(m[1], /transform:\s*scale\(1\.06\)/);
});

test('1.3.3.1-dev2: no fill swap / inset ring left on day pills', () => {
  assert.doesNotMatch(css, /\.chip\.day(\.on)?:focus \{/);
  assert.doesNotMatch(css, /background:\s*#fff\s*!important/);
});

test('1.3.3.1-dev2: both scroll rows keep room for the scaled ring', () => {
  assert.match(css, /html\.tv \.guide \.chips,\s*html\.tv \.guide \.days \{\s*padding: 8px 16px;\s*margin: -8px -16px;/);
});
