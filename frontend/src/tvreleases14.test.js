// node --test frontend/src/tvreleases14.test.js -- 1.1-dev14: grayed GitHub release rows say why (stored version in
// the text) + the "Zapp never goes backwards" line. No allow-older option: stored / older stay disabled.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { relOpt, relOpts, relLabel, whyText, anyBack, pickFirst } from './tvreleases.js';

const en = JSON.parse(readFileSync(new URL('./locales/en.json', import.meta.url), 'utf8'));
const get = (k) => k.split('.').reduce((o, p) => o?.[p], en);
const tr = (k, p) => {
  const v = get(k);
  return typeof v === 'string' ? v.replace(/\{(\w+)\}/g, (_, n) => String(p?.[n] ?? '')) : k;
};
const it = (o) => ({ tag: 'v1.2', version: '1.2', published: '2026-12-16T10:00:00Z', prerelease: false, latest: false,
  has_apk: true, has_sha: true, stored: false, newer: null, note: '', ...o });

test('stored 1.2.1, GitHub has 1.1 and 1.2: both grayed, label + tooltip name the stored version', () => {
  const opts = relOpts([it({ tag: 'v1.2', version: '1.2', latest: true }), it({ tag: 'v1.1', version: '1.1' })], '1.2.1');
  assert.deepEqual(opts.map((o) => o.disabled), [true, true]);
  assert.equal(relLabel(opts[0], tr), 'v1.2 (2026-12-16) — latest, older than stored 1.2.1');
  assert.equal(whyText(opts[1], tr), 'Older than stored 1.2.1: TVs cannot install a lower version code.');
  assert.equal(pickFirst(opts), '');
  assert.equal(anyBack(opts), true);
});

test('same version: "same as stored"', () => {
  const s = relOpt(it({ version: '1.2.1', stored: true }), '1.2.1');
  assert.equal(whyText(s, tr), 'Same as stored 1.2.1: already in Zapp.');
  assert.equal(relLabel(s, tr), 'v1.2 (2026-12-16) — stored');
  const eq = relOpt(it({ version: '1.2.0', newer: false }), '1.2'); // same number, other spelling
  assert.equal(eq.disabled, true);
  assert.equal(relLabel(eq, tr), 'v1.2 (2026-12-16) — same as stored 1.2');
});

test('newer rows stay selectable; no stored version: generic reason, no "backwards" line', () => {
  const opts = relOpts([it({ tag: 'v1.3', version: '1.3' })], '1.2.1');
  assert.equal(opts[0].disabled, false);
  assert.equal(anyBack(opts), false);
  const g = relOpt(it({ version: '1.1', newer: false }), undefined);
  assert.equal(whyText(g, tr), get('tvapp.gh.whyOlder'));
  assert.equal(relLabel(g, tr), 'v1.2 (2026-12-16) — older');
  assert.equal(anyBack(null), false);
});

test('en.json: noBack line and no allow-older strings', () => {
  assert.equal(get('tvapp.gh.noBack'), 'Zapp never goes backwards: only newer versions can be fetched.');
  assert.equal(JSON.stringify(en).toLowerCase().includes('allow older'), false);
  const svelte = readFileSync(new URL('./TvAppSettings.svelte', import.meta.url), 'utf8');
  assert.match(svelte, /\{#if noBack\}<small>\{t\('tvapp\.gh\.noBack'\)\}<\/small>\{\/if\}/);
  assert.equal(/allow_?older/i.test(svelte), false);
});
