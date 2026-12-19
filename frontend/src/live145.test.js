import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

// dev145: EPG day pills get the white TV focus ring; the Live Now pill label is title case.
const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');

test('tv.css: day pills have the white focus ring', () => {
  assert.match(src('./tv.css'), /html\.tv \.guide \.days \.chip\.day:focus-visible[^{]*\{[^}]*outline: 3px solid #fff !important/);
});

test('day pills sit in a D-pad row', () => {
  assert.match(src('./Guide.svelte'), /class="days" data-nav-row/);
});

test('Live Now label is title case', () => {
  assert.equal(JSON.parse(src('./locales/en.json')).guide.liveNow, 'Live Now');
});
