// 1.1-dev12 ADB helper "Keep checking TV connections": form helpers (kaForm / kaBody / kaSame / okTime), per-TV probe
// line (tvProbe), old-helper hint, strings, and the card wiring (no new polling, admin card only).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { INTERVALS, KA_DEFAULT, okTime, kaForm, kaBody, kaSame, tvProbe, kaOld } from './helper.js';

const en = JSON.parse(readFileSync(new URL('./locales/en.json', import.meta.url), 'utf8'));
const get = (k) => k.split('.').reduce((o, p) => o?.[p], en);
const read = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');

test('okTime: 24 h HH:MM only', () => {
  for (const v of ['00:00', '07:30', '23:59']) assert.equal(okTime(v), true, v);
  for (const v of ['24:00', '7:30', '07:60', '', null, 730, '07:30:00']) assert.equal(okTime(v), false, String(v));
});

test('kaForm: server value -> form, defaults for missing / odd values', () => {
  assert.deepEqual(kaForm(null), { enabled: false, interval: 15, useQuiet: false, from: '23:00', to: '07:00' });
  assert.deepEqual(kaForm(KA_DEFAULT), kaForm(null));
  assert.deepEqual(kaForm({ enabled: true, intervalMin: 30, quiet: { from: '22:00', to: '06:00' } }),
    { enabled: true, interval: 30, useQuiet: true, from: '22:00', to: '06:00' });
  assert.equal(kaForm({ enabled: 'yes', intervalMin: 7 }).enabled, false);
  assert.equal(kaForm({ intervalMin: 7 }).interval, 15);
  assert.equal(kaForm({ quiet: { from: 'x', to: '06:00' } }).useQuiet, false);
});

test('kaBody: form -> PUT value; bad quiet hours or interval -> null; round trip', () => {
  assert.deepEqual(kaBody({ enabled: true, interval: 10, useQuiet: false, from: '23:00', to: '07:00' }),
    { enabled: true, intervalMin: 10, quiet: null });
  assert.deepEqual(kaBody({ enabled: true, interval: '60', useQuiet: true, from: '23:00', to: '07:00' }),
    { enabled: true, intervalMin: 60, quiet: { from: '23:00', to: '07:00' } });
  assert.equal(kaBody({ enabled: true, interval: 15, useQuiet: true, from: '07:00', to: '07:00' }), null);
  assert.equal(kaBody({ enabled: true, interval: 15, useQuiet: true, from: '', to: '07:00' }), null);
  assert.equal(kaBody({ enabled: true, interval: 7, useQuiet: false }), null);
  assert.equal(kaBody(null), null);
  for (const n of INTERVALS) {
    const v = { enabled: true, intervalMin: n, quiet: { from: '01:00', to: '02:00' } };
    assert.deepEqual(kaBody(kaForm(v)), v);
  }
  assert.deepEqual(INTERVALS, [5, 10, 15, 30, 60]);
});

test('kaSame: dirty check', () => {
  const a = { enabled: true, intervalMin: 15, quiet: null };
  assert.equal(kaSame(a, { ...a }), true);
  assert.equal(kaSame(a, { ...a, intervalMin: 30 }), false);
  assert.equal(kaSame(null, a), false);
});

test('tvProbe: last checked, skip note wins, then busy, then probe detail', () => {
  const now = 1_800_000_000;
  assert.deepEqual(tvProbe({ device_id: 1 }, now, []), { checked: null, note: '' });
  assert.deepEqual(tvProbe({ device_id: 1, last_probe: now - 120 }, now).checked, ['devices.ago.min', { n: 2 }]);
  assert.equal(tvProbe({ device_id: 1, skip: 'quiet', detail: 'adb refused' }, now).note, 'helper.tv.skip.quiet');
  assert.equal(tvProbe({ device_id: 1, skip: 'in use' }, now).note, 'helper.tv.skip.inUse');
  assert.equal(tvProbe({ device_id: 1, detail: 'ok' }, now, [1]).note, 'helper.tv.skip.playing');
  assert.equal(tvProbe({ device_id: 1, detail: 'no route/timeout' }, now).note, 'helper.tv.why.noRoute');
  assert.equal(tvProbe({ device_id: 1, detail: 'ok' }, now).note, '');
  assert.equal(tvProbe({ device_id: 1, skip: 'bogus' }, now).note, '');
  assert.deepEqual(tvProbe(null, now), { checked: null, note: '' });
});

test('kaOld: helpers before dev12 ignore the setting', () => {
  for (const v of ['1.1-dev9', '1.1-dev10', '1.1-dev11']) assert.equal(kaOld(v), true, v);
  for (const v of ['1.1-dev12', '1.1', '1.2', null, undefined]) assert.equal(kaOld(v), false, String(v));
});

test('strings exist for every key the card and tvProbe use', () => {
  for (const k of ['helper.tv.checked', 'helper.ka.title', 'helper.ka.on', 'helper.ka.onHint', 'helper.ka.every',
    'helper.ka.min', 'helper.ka.quiet', 'helper.ka.from', 'helper.ka.to', 'helper.ka.tz', 'helper.ka.save',
    'helper.ka.saved', 'helper.ka.bad', 'helper.ka.limits', 'helper.ka.old'])
    assert.equal(typeof get(k), 'string', k);
  for (const s of ['quiet', 'playing', 'in use', 'job'])
    assert.equal(typeof get(tvProbe({ skip: s }, 0).note), 'string', s);
  for (const d of ['adb refused', 'no route/timeout', 'unauthorized', 'offline'])
    assert.equal(typeof get(tvProbe({ detail: d }, 0).note), 'string', d);
  assert.match(get('helper.ka.limits'), /other apps/);
  assert.match(get('helper.ka.limits'), /Wi-Fi/);
});

test('card wiring: Save via /api/settings helperKeepalive, no new timers, labelled controls', () => {
  const src = read('./HelperSettings.svelte');
  assert.match(src, /helperKeepalive: v/);
  assert.equal((src.match(/setTimeout|setInterval/g) || []).length, 1, 'only the existing card poll timer');
  for (const id of ['helper-ka-every', 'helper-ka-from', 'helper-ka-to'])
    assert.match(src, new RegExp(`for="${id}"`), id);
  assert.match(src, /tvProbe\(tv, now, data\.busy\)/);
});
