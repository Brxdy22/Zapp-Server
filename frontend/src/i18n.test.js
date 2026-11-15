// node --test frontend/src/i18n.test.js
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { flat, fill, tr, trp } from './i18n-core.js';
import { SHELL, splitEn, inShell } from './i18n-shell.js';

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

test('every literal t()/tp() key in the sources is in en.json', () => {
  const en = flat(JSON.parse(readFileSync(new URL('./locales/en.json', import.meta.url))));
  const dir = new URL('./', import.meta.url);
  const re = /\b(?:t|tp|tt|ttp)\(\s*['"`]([a-zA-Z0-9_.]+)['"`]\s*[,)]/g;
  const missing = [];
  for (const f of readdirSync(dir)) {
    if (!/\.(svelte|js)$/.test(f) || f.endsWith('.test.js')) continue;
    for (const m of readFileSync(new URL(f, dir), 'utf8').matchAll(re))
      if (!en.has(m[1]) && !en.has(m[1] + '.other')) missing.push(`${f}: ${m[1]}`);
  }
  assert.deepEqual(missing, []);
});

test('miss callback: "" while a chunk loads, key when really missing, hit path never calls it', () => {
  let calls = 0;
  const wait = (k) => (calls++, k.startsWith('lazy.') ? '' : undefined);
  assert.equal(tr(null, base, 'lazy.x', null, wait), '');
  assert.equal(tr(null, base, 'nope.key', null, wait), 'nope.key');
  assert.equal(trp(null, base, enR, enR, 'lazy.n', 2, null, wait), '');
  assert.equal(trp(null, base, enR, enR, 'zz', 2, null, wait), 'zz');
  calls = 0;
  assert.equal(tr(de, base, 'x', null, wait), 'X');
  assert.equal(trp(null, base, enR, enR, 'n', 1, null, wait), '1 item');
  assert.equal(calls, 0);
});

test('splitEn: shell + parts hold every en.json string exactly once', () => {
  const raw = JSON.parse(readFileSync(new URL('./locales/en.json', import.meta.url)));
  const { main, parts } = splitEn(raw);
  const all = flat(main);
  const shellKeys = [...all.keys()];
  for (const s in parts)
    for (const [k, v] of flat(parts[s], s)) {
      assert.ok(!all.has(k), 'twice: ' + k);
      all.set(k, v);
    }
  assert.deepEqual([...all].sort(), [...flat(raw)].sort());
  for (const p of SHELL) assert.ok(shellKeys.some((k) => inShell(k, [p])), 'stale SHELL entry: ' + p);
  for (const s in parts) assert.ok(!SHELL.includes(s));
  assert.equal(all.get('catalog.live'), raw.catalog.live); // a key path moves out of its section
  assert.equal(parts.catalog.live, undefined);
});

test('every literal key used by a main-bundle module (static imports from main.js) is in the shell', () => {
  const dir = new URL('./', import.meta.url);
  const en = flat(JSON.parse(readFileSync(new URL('./locales/en.json', import.meta.url))));
  const secs = new Set([...en.keys()].map((k) => k.split('.')[0]));
  const lit = /['"`]([a-zA-Z0-9_]+\.[a-zA-Z0-9_.]+)['"`]/g;
  const imp = /import\s+(?:[^'"]*?from\s+)?['"]\.\/([^'"]+)['"]/g;
  const seen = new Set();
  const out = [];
  const walk = (f) => {
    if (seen.has(f) || !/\.(svelte|js)$/.test(f)) return;
    seen.add(f);
    const src = readFileSync(new URL(f, dir), 'utf8');
    for (const { 1: k } of src.matchAll(lit))
      if (secs.has(k.split('.')[0]) && (en.has(k) || en.has(k + '.other')) && !inShell(k)) out.push(`${f}: ${k}`);
    for (const m of src.matchAll(imp)) walk(m[1]);
  };
  walk('main.js');
  assert.ok(seen.has('App.svelte') && seen.has('Guide.svelte') && seen.has('Player.svelte'));
  assert.deepEqual(out, [], 'add these to SHELL in i18n-shell.js (or load them with lazy()/need())');
});
