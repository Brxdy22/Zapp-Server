// node --test frontend/src/chprof.test.js
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { cpOptions, cpValue } from './chprof.js';
import { ADMIN_SECTIONS } from './access.js';

const read = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');

test('cpValue: "all" or a positive id, junk = all', () => {
  assert.equal(cpValue('all'), 'all');
  assert.equal(cpValue('7'), 7);
  assert.equal(cpValue(12), 12);
  for (const v of ['0', '-1', '1.5', '', null, undefined, 'x', '07', '1234567890123']) assert.equal(cpValue(v), 'all', String(v));
});

test('cpOptions: All first, counts, a saved profile gone stays listed', () => {
  const list = [{ id: 9, name: 'Adults', count: 3 }, { id: 7, name: 'Main', count: null }];
  const lab = (n) => `${n} ch`;
  const miss = (id) => `#${id} gone`;
  assert.deepEqual(cpOptions(list, 'all', 'All', lab, miss), [
    { value: 'all', label: 'All' },
    { value: '9', label: 'Adults (3 ch)' },
    { value: '7', label: 'Main' },
  ]);
  assert.deepEqual(cpOptions(list, 4, 'All', lab, miss).at(-1), { value: '4', label: '#4 gone' });
  assert.equal(cpOptions([], 'all', 'All', lab, miss).length, 1);
});

test('ChanProfile.svelte: one GET, one PUT, labelled select; Settings gate, admin + web only; strings', () => {
  const s = read('./ChanProfile.svelte');
  assert.ok(s.includes("fetch('/api/settings/channel-profiles')"));
  assert.ok(s.includes('JSON.stringify({ channelProfile: v })'));
  assert.match(s, /aria-labelledby="chprof-h"/);
  assert.match(s, /role="status"/);
  assert.ok(!/\$effect/.test(s), 'no per-render work');
  const set = read('./Settings.svelte');
  assert.ok(set.includes("{#if shows(who, 'chprof')}{#if !TV}{#await lazy(import('./ChanProfile.svelte'), 'chprof')"));
  assert.ok(ADMIN_SECTIONS.includes('chprof'));
  const en = JSON.parse(read('./locales/en.json'));
  for (const k of ['title', 'hint', 'all', 'count', 'missing', 'saved']) assert.ok(en.chprof[k], k);
});
