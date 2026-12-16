// node --test frontend/src/tvreleases13.test.js -- 1.1-dev13 TV app: APK-only upload + GitHub releases picker
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, existsSync } from 'node:fs';
import { cmpVer, isOlder, day, relOpt, relOpts, relLabel, whyText, pickFirst, markStored, relErr, storedKey } from './tvreleases.js';

const en = JSON.parse(readFileSync(new URL('./locales/en.json', import.meta.url), 'utf8'));
const get = (k) => k.split('.').reduce((o, p) => o?.[p], en);
const tr = (k, p) => {
  const v = get(k);
  return typeof v === 'string' ? v.replace(/\{(\w+)\}/g, (_, n) => String(p?.[n] ?? '')) : k;
};
const card = readFileSync(new URL('./TvAppSettings.svelte', import.meta.url), 'utf8');

const it = (o = {}) => ({
  tag: 'v1.2', name: 'Zapp TV 1.2', version: '1.2', published: '2026-12-16T10:00:00Z', prerelease: false, latest: false,
  size: 1000, has_apk: true, has_sha: true, stored: false, newer: true, note: '', ...o,
});

test('cmpVer: numeric per part, v prefix ok, null for non-versions', () => {
  assert.equal(cmpVer('1.10', '1.9'), 1);
  assert.equal(cmpVer('1.2', '1.2.0'), 0);
  assert.equal(cmpVer('v1.1.2', '1.2'), -1);
  assert.equal(cmpVer('2.0', '1.99.99'), 1);
  assert.equal(cmpVer('nightly', '1.2'), null);
  assert.equal(cmpVer('1.2', undefined), null);
});

test('isOlder: server newer=false, or version not above the stored one; stored items are not older', () => {
  assert.equal(isOlder(it({ version: '1.1' }), '1.2'), true);
  assert.equal(isOlder(it({ version: '1.2' }), '1.2'), true);
  assert.equal(isOlder(it({ version: '1.3' }), '1.2'), false);
  assert.equal(isOlder(it({ version: '1.3', newer: false }), '1.2'), true);
  assert.equal(isOlder(it({ version: null, newer: null }), '1.2'), false);
  assert.equal(isOlder(it({ version: '1.1' }), undefined), false); // nothing stored
  assert.equal(isOlder(it({ version: '1.2', stored: true }), '1.2'), false);
});

test('relOpt: marks, disabled rules and reasons', () => {
  const a = relOpt(it({ version: '1.3', latest: true }), '1.2');
  assert.deepEqual([a.value, a.date, a.marks, a.disabled, a.why], ['v1.2', '2026-12-16', ['latest'], false, null]);
  const s = relOpt(it({ stored: true }), '1.2');
  assert.deepEqual([s.marks, s.disabled, s.why], [['stored'], true, { key: 'tvapp.gh.whySame', vars: { v: '1.2' } }]);
  const o = relOpt(it({ tag: 'v1.1', version: '1.1', prerelease: true }), '1.2');
  assert.deepEqual([o.marks, o.disabled, o.why], [['pre', 'older'], true, { key: 'tvapp.gh.whyOlderThan', vars: { v: '1.2' } }]);
  const n = relOpt(it({ version: '1.3', has_apk: false, note: 'no APK asset' }), '1.2');
  assert.deepEqual([n.disabled, n.why], [true, { text: 'no APK asset' }]);
  assert.deepEqual(relOpt(it({ version: '1.3', has_sha: false }), '1.2').why, { key: 'tvapp.gh.noSha' });
  assert.deepEqual(relOpt(it({ version: '1.3', has_apk: false }), '1.2').why, { key: 'tvapp.gh.noApk' });
  assert.equal(relOpt(it({ tag: '' }), '1.0').disabled, true);
  assert.equal(day(null), '');
  assert.deepEqual(relOpts(null, '1.2'), []);
});

test('relLabel / whyText: readable option text from en.json', () => {
  assert.equal(relLabel(relOpt(it({ version: '1.3', latest: true }), '1.2'), tr), 'v1.2 (2026-12-16) — latest');
  assert.equal(relLabel(relOpt(it({ stored: true, latest: true }), '1.2'), tr), 'v1.2 (2026-12-16) — latest, stored');
  assert.equal(relLabel(relOpt(it({ tag: 'x', version: null, published: null, has_sha: false, note: 'no .sha256 asset' }), '1.2'), tr), 'x — no .sha256 asset');
  const old = relOpt(it({ version: '1.0' }), '1.2');
  assert.equal(whyText(old, tr), 'Older than stored 1.2: TVs cannot install a lower version code.');
  assert.equal(whyText(relOpt(it({ version: '1.3' }), '1.2'), tr), '');
});

test('pickFirst / markStored', () => {
  const opts = relOpts([it({ tag: 'v1.3', stored: true }), it({ tag: 'v1.2', version: '1.4' }), it({ tag: 'v1.1' })], '1.3');
  assert.equal(pickFirst(opts), 'v1.2');
  assert.equal(pickFirst([]), '');
  const items = [it({ tag: 'v1.3', version: '1.3', stored: true }), it({ tag: 'v1.2', version: '1.2' })];
  assert.deepEqual(markStored(items, 'v1.2').map((x) => x.stored), [false, true]);
  assert.deepEqual(markStored(items, '', '1.3.0').map((x) => x.stored), [true, false]);
  assert.deepEqual(markStored(null, 'v1'), []);
});

test('relErr: server text wins, else per status', () => {
  assert.deepEqual(relErr(409, { error: 'a fetch or upload is running' }), ['tvapp.errServer', { error: 'a fetch or upload is running' }]);
  assert.equal(relErr(429, {})[0], 'tvapp.gh.errRate');
  assert.equal(relErr(502, null)[0], 'tvapp.gh.errGh');
  assert.equal(relErr(503, null)[0], 'tvapp.gh.errReady');
  assert.equal(relErr(404, null)[0], 'tvapp.gh.errMissing');
  assert.equal(relErr(409, null)[0], 'tvapp.gh.errBusy');
  assert.equal(relErr(403, null)[0], 'tvapp.errAdmin');
  assert.deepEqual(relErr(500, null), ['common.failedHttp', { status: 500 }]);
});

test('storedKey: upload.* or result.*, "Stored 1.2 (34), read from the APK."', () => {
  const up = storedKey({ current: { versionName: '1.2', versionCode: 34 }, upload: { versionName: '1.2', versionCode: 34, package: 'x' } });
  assert.equal(tr(up[0], up[1]), 'Stored 1.2 (34), read from the APK.');
  assert.deepEqual(storedKey({ result: { version: '1.3', code: 35, stored: true } }), ['tvapp.storedApk', { v: '1.3', code: '35' }]);
  assert.deepEqual(storedKey({ current: { versionName: '1.1' } }), ['tvapp.uploaded', { v: '1.1' }]);
  assert.equal(storedKey(null), null);
});

test('every tvapp.gh key used is in en.json; removed upload-form strings are gone', () => {
  for (const k of ['title', 'openToLoad', 'loading', 'load', 'refresh', 'pick', 'empty', 'fetch', 'fetching', 'fetchAria', 'hint', 'listed',
    'throttled', 'whyStored', 'whySame', 'whyOlder', 'whyOlderThan', 'noBack', 'mark.olderThan', 'mark.same', 'noApk', 'noSha', 'errRate', 'errGh', 'errReady', 'errMissing', 'errBusy', 'mark.latest', 'mark.pre',
    'mark.stored', 'mark.older'])
    assert.equal(typeof get(`tvapp.gh.${k}`), 'string', k);
  for (const k of ['storedApk', 'fileHint']) assert.equal(typeof get(`tvapp.${k}`), 'string', k);
  for (const k of ['metaFile', 'metaHint', 'versionName', 'versionCode', 'verPh', 'codePh', 'filled', 'filledName', 'mismatch', 'swapHint', 'swap',
    'errJson', 'errJsonFields', 'errJsonBig', 'errJsonRead', 'errVer', 'errCode'])
    assert.equal(get(`tvapp.${k}`), undefined, k);
  assert.equal(existsSync(new URL('./tvupload.js', import.meta.url)), false);
});

test('card: upload sends only the APK, no version boxes; release list loads on first open, never on page load', () => {
  const fd = [...card.matchAll(/fd\.append\('(\w+)'/g)].map((m) => m[1]);
  assert.deepEqual(fd, ['file']);
  assert.ok(!/versionName'|versionCode'|tvapp\.swap|accept="\.json/.test(card));
  assert.match(card, /accept="\.apk,application\/vnd\.android\.package-archive"/);
  // the only top-level call on mount is load() (GET /api/tvapp); the release list is behind loadRel()
  assert.ok(!/^\s*loadRel\(/m.test(card), 'loadRel not called at top level');
  assert.match(card, /onfocus=\{\(\) => loadRel\(\)\}/);
  assert.match(card, /fetch\(`\/api\/tvapp\/releases\$\{refresh \? '\?refresh=1' : ''\}`/);
  assert.match(card, /fetch\('\/api\/tvapp\/fetch', \{ method: 'POST'/);
  assert.match(card, /<label for="tvapp-rel">/);
  assert.match(card, /id="tvapp-rel"/);
  // tvreleases.js stays out of the shared tvapp.js (Devices chunk)
  assert.ok(!/releases/.test(readFileSync(new URL('./tvapp.js', import.meta.url), 'utf8')));
});
