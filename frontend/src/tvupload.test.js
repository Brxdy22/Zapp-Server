// node --test frontend/src/tvupload.test.js -- 1.1-dev10 TV APK upload form helpers
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { normVer, normCode, verFromName, splitPick, parseMeta, readMeta, fieldErrs, swapped, short, MAX_META } from './tvupload.js';

const en = JSON.parse(readFileSync(new URL('./locales/en.json', import.meta.url), 'utf8'));
const get = (k) => k.split('.').reduce((o, p) => o?.[p], en);
const blob = (name, text, size) => ({ name, size: size ?? text.length, text: async () => text });

test('normalise: trim, leading v dropped, codes trimmed only', () => {
  assert.equal(normVer(' v1.2 '), '1.2');
  assert.equal(normVer('V 1.1.2'), '1.1.2');
  assert.equal(normVer('1.2'), '1.2');
  assert.equal(normVer(null), '');
  assert.equal(normVer('vv1.2'), 'v1.2'); // only one v: still invalid after
  assert.equal(normCode(' 34 '), '34');
  assert.equal(normCode(undefined), '');
});

test('filename prefill: zapp-tv-<ver>.apk, v prefix, duplicate suffix; else empty', () => {
  assert.equal(verFromName('zapp-tv-1.2.apk'), '1.2');
  assert.equal(verFromName('zapp-tv-v1.1.2.apk'), '1.1.2');
  assert.equal(verFromName('Zapp-TV-1.2.APK'), '1.2');
  assert.equal(verFromName('zapp-tv-1.2 (1).apk'), '1.2');
  assert.equal(verFromName('zapp-tv-1.2.json'), '1.2');
  assert.equal(verFromName('zapp-tv-1.0.0.1.apk'), '1.0.0.1');
  for (const n of ['zapp-tv.apk', 'app-release.apk', 'zapp-tv-1.apk', 'zapp-tv-1.2.apk.sha256', 'zapp-tv-1.2-debug.apk', 'zapp-tv-12345.1.apk', 'x-zapp-tv-1.2.apk', '', null])
    assert.equal(verFromName(n), '', String(n));
});

test('one picker: first .apk and first .json', () => {
  const a = { name: 'zapp-tv-1.2.apk' }, j = { name: 'zapp-tv-1.2.json' }, s = { name: 'zapp-tv-1.2.apk.sha256' };
  assert.deepEqual(splitPick([j, s, a]), { apk: a, meta: j });
  assert.deepEqual(splitPick([a]), { apk: a, meta: null });
  assert.deepEqual(splitPick([j]), { apk: null, meta: j });
  assert.deepEqual(splitPick(null), { apk: null, meta: null });
});

test('version file JSON: parse + same rules as the boxes', () => {
  assert.deepEqual(parseMeta('{"versionName":"1.2","versionCode":34}'), { ok: true, name: '1.2', code: 34 });
  assert.deepEqual(parseMeta('{"versionName":"v1.1.2","versionCode":"33"}'), { ok: true, name: '1.1.2', code: 33 });
  for (const bad of ['', 'nope', '{', '[1,2]', 'null', '"1.2"', '42']) assert.deepEqual(parseMeta(bad), { ok: false, key: 'tvapp.errJson' }, bad);
  for (const bad of [
    '{}',
    '{"versionName":"1.2"}',
    '{"versionCode":34}',
    '{"versionName":"34","versionCode":"1.2"}',
    '{"versionName":"1.2","versionCode":0}',
    '{"versionName":"1.2","versionCode":34.5}',
    '{"versionName":"1.2","versionCode":true}',
    '{"versionName":1.2,"versionCode":34}',
    '{"versionName":"1.2-beta","versionCode":34}',
  ])
    assert.deepEqual(parseMeta(bad), { ok: false, key: 'tvapp.errJsonFields' }, bad);
});

test('readMeta: size cap before reading, read errors caught', async () => {
  assert.deepEqual(await readMeta(blob('zapp-tv-1.2.json', '{"versionName":"1.2","versionCode":34}')), { ok: true, name: '1.2', code: 34 });
  let read = false;
  const big = { name: 'x.json', size: MAX_META + 1, text: async () => ((read = true), '{}') };
  assert.deepEqual(await readMeta(big), { ok: false, key: 'tvapp.errJsonBig' });
  assert.equal(read, false, 'big file never read');
  assert.deepEqual(await readMeta(blob('e.json', '', 0)), { ok: false, key: 'tvapp.errJsonBig' });
  assert.deepEqual(await readMeta({ name: 'x.json', size: 5, text: async () => { throw new Error('x'); } }), { ok: false, key: 'tvapp.errJsonRead' });
  assert.deepEqual(await readMeta(null), { ok: false, key: 'tvapp.errJsonRead' });
  assert.deepEqual(await readMeta(blob('x.json', '{oops')), { ok: false, key: 'tvapp.errJson' });
});

test('per-field errors name the wrong box with an example', () => {
  assert.deepEqual(fieldErrs('1.2', '34'), { ver: '', code: '' });
  assert.deepEqual(fieldErrs('34', '1.2'), { ver: 'tvapp.errVer', code: 'tvapp.errCode' });
  assert.deepEqual(fieldErrs('zapp-tv-1.2.apk', '34'), { ver: 'tvapp.errVer', code: '' });
  assert.deepEqual(fieldErrs('1.2', ''), { ver: '', code: 'tvapp.errCode' });
  assert.deepEqual(fieldErrs(normVer('v1.2'), normCode(' 34 ')), { ver: '', code: '' });
  assert.match(get('tvapp.errVer'), /^Version name .*1\.2/);
  assert.match(get('tvapp.errCode'), /^Version code .*34/);
});

test('swap hint: plain number in name box + dotted version in code box', () => {
  assert.equal(swapped('34', '1.2'), true);
  assert.equal(swapped(' 34 ', 'v1.1.2'), true);
  assert.equal(swapped('1.2', '34'), false);
  assert.equal(swapped('34', '35'), false);
  assert.equal(swapped('', '1.2'), false);
  assert.equal(swapped('34', ''), false);
});

test('short file names in messages', () => {
  assert.equal(short('zapp-tv-1.2.json'), 'zapp-tv-1.2.json');
  assert.equal(short('a'.repeat(100)).length, 60);
});

test('every message key exists in en.json, with its {f} / {a} {b} slots', () => {
  for (const k of ['errVer', 'errCode', 'errJson', 'errJsonFields', 'errJsonBig', 'errJsonRead', 'filled', 'filledName', 'mismatch', 'swapHint', 'swap', 'metaFile', 'metaHint', 'verPh', 'codePh'])
    assert.equal(typeof get(`tvapp.${k}`), 'string', k);
  for (const k of ['errJson', 'errJsonFields', 'errJsonBig', 'errJsonRead', 'filled', 'filledName']) assert.match(get(`tvapp.${k}`), /\{f\}/, k);
  assert.match(get('tvapp.mismatch'), /\{a\}.*\{b\}/);
  assert.equal(get('tvapp.filled').replace('{f}', 'zapp-tv-1.2.json'), 'Filled from zapp-tv-1.2.json.');
});
