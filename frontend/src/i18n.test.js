// node --test frontend/src/i18n.test.js
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { flat, fill, tr, trp } from './i18n-core.js';

const base = flat({ a: { b: 'Hi {name}' }, n: { one: '{count} item', other: '{count} items' }, x: 'X' });
const de = flat({ a: { b: 'Hallo {name}' }, n: { other: '{count} Dinge' } });
const enR = new Intl.PluralRules('en');
const deR = new Intl.PluralRules('de');

test('dot path, vars, fallback order', () => {
  assert.equal(tr(null, base, 'a.b', { name: 'Bo' }), 'Hi Bo');
  assert.equal(tr(de, base, 'a.b', { name: 'Bo' }), 'Hallo Bo');
  assert.equal(tr(de, base, 'x'), 'X'); // missing in de -> English
  assert.equal(tr(de, base, 'nope.key'), 'nope.key'); // missing everywhere -> key
  assert.equal(fill('{a} {b}', { a: 1 }), '1 {b}'); // unknown var stays
  assert.equal(tr(null, base, 'a.b'), 'Hi {name}'); // no vars, no replace
});

test('plural', () => {
  assert.equal(trp(null, base, enR, enR, 'n', 1), '1 item');
  assert.equal(trp(null, base, enR, enR, 'n', 3), '3 items');
  assert.equal(trp(de, base, deR, enR, 'n', 1), '1 Dinge'); // de has no .one -> de .other
  assert.equal(trp(null, base, enR, enR, 'zz', 2), 'zz');
});

test('en.json has the reserved backup keys', () => {
  const en = flat(JSON.parse(readFileSync(new URL('./locales/en.json', import.meta.url))));
  assert.equal(en.get('settings.data.state.preview'), 'File from {date}, Zapp {version}');
  assert.equal(trp(null, en, enR, enR, 'settings.data.state.counts.layouts', 2), '2 dashboard layouts');
});
