// dev91 (1.0 plan S7): Settings > EPG time offset control (helpers + the component's a11y / wiring).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { MAX, STEP, clampOff, fmtOff, stepOff, toSetting } from './epgoff.js';

const read = (p) => readFileSync(new URL(p, import.meta.url), 'utf8');

test('clampOff: whole minutes in -720..720, junk and empty = 0', () => {
  assert.equal(MAX, 720);
  assert.equal(clampOff(90), 90);
  assert.equal(clampOff(-45), -45);
  assert.equal(clampOff('30'), 30);
  assert.equal(clampOff(' -60 '), -60);
  assert.equal(clampOff('7,6'), 8);
  assert.equal(clampOff(12.4), 12);
  assert.equal(clampOff(721), 720);
  assert.equal(clampOff(-9999), -720);
  for (const v of ['', 'abc', null, undefined, NaN, Infinity, -0, '-0']) assert.ok(Object.is(clampOff(v), 0), String(v));
});

test('fmtOff: sign, hours and minutes', () => {
  assert.equal(fmtOff(0), '0');
  assert.equal(fmtOff(90), '+1 h 30 min');
  assert.equal(fmtOff(-45), '−45 min');
  assert.equal(fmtOff(120), '+2 h');
  assert.equal(fmtOff(-720, 'Std.', 'Min.'), '−12 Std.');
  assert.equal(fmtOff(5000), '+12 h');
});

test('toSetting: zeros left out, ids as strings, values clamped; stepOff stays in range', () => {
  assert.deepEqual(toSetting([{ id: 3, offset: 60 }, { id: 4, offset: 0 }, { id: 5, offset: -800 }, { id: 'x', offset: 5 }]), {
    3: 60,
    5: -720,
  });
  assert.deepEqual(toSetting(null), {});
  assert.equal(stepOff(0, 1), STEP);
  assert.equal(stepOff(0, -1), -STEP);
  assert.equal(stepOff(715, 1), 720);
  assert.equal(stepOff(-715, -1), -720);
});

test('EpgOffset.svelte: labelled field per source, named buttons, focus ring, one shared setting', () => {
  const s = read('./EpgOffset.svelte');
  assert.match(s, /<label for="epgoff-\{s\.id\}">/);
  assert.match(s, /id="epgoff-\{s\.id\}"/);
  assert.match(s, /aria-describedby="epgoff-hint epgoff-v-\{s\.id\}"/);
  assert.match(s, /min=\{-MAX\}/);
  assert.match(s, /max=\{MAX\}/);
  for (const k of ['epgoff.less', 'epgoff.more', 'epgoff.resetAria']) assert.ok(s.includes(`t('${k}'`), k);
  assert.match(s, /\.btn:focus-visible,\s*input:focus-visible\s*\{\s*outline: 2px solid var\(--accent\)/);
  assert.match(s, /role="status"/);
  assert.ok(s.includes("JSON.stringify({ epgOffsets: toSetting(list) })"));
  assert.ok(s.includes("fetch('/api/settings/epg-sources')"));
  assert.ok(!/\$effect/.test(s), 'no per-render work: one GET on open, PUT on change');
  // Settings: admin gate + web only, own lazy i18n section
  const set = read('./Settings.svelte');
  assert.ok(set.includes("{#if shows(who, 'epgoff')}{#if !TV}{#await lazy(import('./EpgOffset.svelte'), 'epgoff')"));
  const en = JSON.parse(read('./locales/en.json'));
  for (const k of ['title', 'hint', 'empty', 'none', 'h', 'min', 'less', 'more', 'reset', 'resetAria', 'saved']) assert.ok(en.epgoff[k], k);
});
