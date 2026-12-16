// node --test frontend/src/tvapp.test.js
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { okVersion, okCode, okApk, fmtSize, shortSha, pending, anyPending, statusKey, uploadErr, MAX_APK } from './tvapp.js';

const en = JSON.parse(readFileSync(new URL('./locales/en.json', import.meta.url), 'utf8'));
const get = (k) => k.split('.').reduce((o, p) => o?.[p], en);

test('versionName: 2 to 4 parts of 1-4 digits', () => {
  for (const v of ['1.1', '1.1.1', '10.20.30.40', ' 1.2 ', '1.0']) assert.equal(okVersion(v), true, v);
  for (const v of ['1', '1.', '.1', '1.1.1.1.1', '12345.1', '1.a', 'v1.1', '', null, undefined, '1..1']) assert.equal(okVersion(v), false, String(v));
});

test('versionCode: positive Android int', () => {
  assert.equal(okCode('12'), 12);
  assert.equal(okCode(7), 7);
  assert.equal(okCode(' 3 '), 3);
  assert.equal(okCode('2147483647'), 2147483647);
  for (const v of ['0', '-1', '1.5', 'abc', '', null, undefined, '2147483648', '1e3']) assert.equal(okCode(v), null, String(v));
});

test('APK pick: .apk name, not empty, 80 MB max', () => {
  assert.equal(okApk({ name: 'zapp-tv.apk', size: 1000 }), true);
  assert.equal(okApk({ name: 'ZAPP.APK', size: MAX_APK }), true);
  assert.equal(okApk({ name: 'zapp.zip', size: 1000 }), false);
  assert.equal(okApk({ name: 'zapp.apk', size: 0 }), false);
  assert.equal(okApk({ name: 'zapp.apk', size: MAX_APK + 1 }), false);
  assert.equal(okApk(null), false);
});

test('size and sha formatting', () => {
  assert.equal(fmtSize(0), '0.0 MB');
  assert.equal(fmtSize(1048576), '1.0 MB');
  assert.equal(fmtSize(25.25 * 1048576), '25.3 MB');
  assert.equal(fmtSize(undefined), '');
  assert.equal(shortSha('0123456789abcdef0123'), '0123456789ab');
  assert.equal(shortSha(null), '');
});

test('pending: requested without status, or a non-final step', () => {
  assert.equal(pending({ requested: true, status: null }), true);
  for (const s of ['downloading', 'verifying', 'awaiting-confirm']) assert.equal(pending({ requested: false, status: { state: s } }), true, s);
  for (const s of ['installed', 'failed']) assert.equal(pending({ requested: true, status: { state: s } }), false, s);
  assert.equal(pending({ requested: false, status: null }), false);
  assert.equal(anyPending([{}, { requested: true }]), true);
  assert.equal(anyPending([{}, { status: { state: 'installed' } }]), false);
  assert.equal(anyPending(null), false);
});

test('statusKey: every state maps to an en.json string', () => {
  const cases = [
    [{ requested: true }, 'devices.upd.requested'],
    [{ status: { state: 'downloading', pct: 42 } }, 'devices.upd.downloadingPct', { pct: 42 }],
    [{ status: { state: 'downloading', pct: null } }, 'devices.upd.downloading'],
    [{ status: { state: 'verifying' } }, 'devices.upd.verifying'],
    [{ status: { state: 'awaiting-confirm' } }, 'devices.upd.confirm'],
    [{ status: { state: 'installed' } }, 'devices.upd.installed'],
    [{ status: { state: 'installed', target: '1.1.1' } }, 'devices.upd.installedV', { v: '1.1.1' }],
    [{ status: { state: 'failed', detail: 'bad signature' } }, 'devices.upd.failedWhy', { detail: 'bad signature' }],
    [{ status: { state: 'failed', detail: null } }, 'devices.upd.failed'],
  ];
  for (const [d, k, p] of cases) {
    const r = statusKey(d);
    assert.equal(r[0], k);
    if (p) assert.deepEqual(r[1], p);
    assert.equal(typeof get(k), 'string', k);
  }
  assert.equal(statusKey({}), null);
  assert.equal(statusKey({ status: { state: 'weird' } }), null);
  assert.equal(get('devices.upd.downloadingPct'), 'Downloading {pct}%');
});

test('upload errors: server text first, then by status', () => {
  assert.deepEqual(uploadErr(400, { error: 'not an APK' }), ['tvapp.errServer', { error: 'not an APK' }]);
  assert.equal(uploadErr(413, null)[0], 'tvapp.errBig');
  assert.equal(uploadErr(409, {})[0], 'tvapp.errOlder');
  assert.equal(uploadErr(403, null)[0], 'tvapp.errAdmin');
  assert.deepEqual(uploadErr(502, null), ['common.failedHttp', { status: 502 }]);
  for (const k of ['tvapp.errServer', 'tvapp.errBig', 'tvapp.errOlder', 'tvapp.errAdmin', 'common.failedHttp']) assert.equal(typeof get(k), 'string', k);
});

test('TV app card + Devices: no polling unless an update is on its way, timers cleaned', () => {
  const dev = readFileSync(new URL('./Devices.svelte', import.meta.url), 'utf8');
  assert.match(dev, /if \(!alive \|\| page \|\| TVM\) return;\s*const ms = pollMs\(srv \|\| (?:allC|c)ounts\(list\), document\.hidden\);/);
  assert.match(dev, /clearTimeout\(pollT\);\s*document\.removeEventListener\('visibilitychange', vis\)/);
  assert.ok(!/setInterval\(load/.test(dev));
  const card = readFileSync(new URL('./TvAppSettings.svelte', import.meta.url), 'utf8');
  assert.ok(!/setInterval|setTimeout/.test(card), 'card never polls');
  assert.match(card, /accept="\.apk/);
  for (const k of card.matchAll(/t\('(tvapp\.[\w.]+)'/g)) assert.equal(typeof get(k[1]), 'string', k[1]);
  for (const k of dev.matchAll(/t\('(devices\.upd\.[\w.]+)'/g)) assert.equal(typeof get(k[1]), 'string', k[1]);
});

test('1.1-dev5 GitHub fetch helpers: repo rule, modes, last check line', async () => {
  const { okRepo, lastKey, AUTO_MODES } = await import('./tvapp.js');
  assert.deepEqual(AUTO_MODES, ['off', 'fetch', 'update']);
  for (const ok of ['Brxdy22/Zapp-AndroidTV', 'a/b', 'org-x/repo.name_1']) assert.ok(okRepo(ok), ok);
  for (const bad of ['', 'a', 'a/b/c', '../x', 'a/..', 'a/.', '-a/b', 'a b/c', 'https://github.com/a/b', null]) assert.ok(!okRepo(bad), bad);
  assert.equal(lastKey(null), null);
  assert.deepEqual(lastKey({ at: 1, ok: false, error: 'GitHub unreachable (ConnectError)' }), ['tvapp.auto.lastFail', { error: 'GitHub unreachable (ConnectError)' }]);
  assert.deepEqual(lastKey({ at: 1, ok: true, version: '1.1', stored: true }), ['tvapp.auto.lastStored', { v: '1.1' }]);
  assert.deepEqual(lastKey({ at: 1, ok: true, version: '1.1', stored: false }), ['tvapp.auto.lastOk', { v: '1.1' }]);
  for (const m of AUTO_MODES) assert.equal(typeof get(`tvapp.auto.${m}`), 'string', m);
  for (const k of ['lastFail', 'lastStored', 'lastOk']) assert.equal(typeof get(`tvapp.auto.${k}`), 'string', k);
  const card = readFileSync(new URL('./TvAppSettings.svelte', import.meta.url), 'utf8');
  assert.match(card, /fetch\('\/api\/tvapp\/check', \{ method: 'POST' \}\)/);
});

test('1.1-dev10 upload form: labelled boxes, per-field errors, version file read locally, never uploaded', () => {
  const card = readFileSync(new URL('./TvAppSettings.svelte', import.meta.url), 'utf8');
  assert.match(card, /from '\.\/tvupload\.js'/);
  // visible labels (not just placeholders); code box is text so "1.2" / "v34" reach the checks instead of vanishing
  assert.match(card, /<label class="fld"><span>\{t\('tvapp\.versionName'\)\}<\/span>/);
  assert.match(card, /<label class="fld"><span>\{t\('tvapp\.versionCode'\)\}<\/span>/);
  assert.ok(!/type="number"/.test(card), 'code box is not type=number');
  assert.match(card, /aria-invalid=\{!!err\.ver\} aria-describedby=\{err\.ver \? 'tvapp-vn-err'/);
  assert.match(card, /aria-invalid=\{!!err\.code\}/);
  assert.match(card, /id="tvapp-vn-err"/);
  assert.match(card, /id="tvapp-vc-err"/);
  assert.match(card, /input\[aria-invalid='true'\]/);
  // normalised before checks, FormData only carries name, code and the APK
  assert.match(card, /ver = normVer\(ver\);\s*code = normCode\(code\);\s*err = fieldErrs\(ver, code\);/);
  const fd = [...card.matchAll(/fd\.append\('(\w+)'/g)].map((m) => m[1]);
  assert.deepEqual(fd, ['versionName', 'versionCode', 'file']);
  assert.match(card, /accept="\.json,application\/json"/);
  assert.match(card, /onclick=\{swap\}>\{t\('tvapp\.swap'\)\}/);
  // the shared tvapp.js (also in Devices) does not carry the form helpers
  const lib = readFileSync(new URL('./tvapp.js', import.meta.url), 'utf8');
  assert.ok(!/parseMeta|verFromName/.test(lib));
});
