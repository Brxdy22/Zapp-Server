// 1.1-dev8 Settings > Devices shows the true state: last seen (relative), unconfirmed rule, finished runs never in
// progress, orphan rows dropped on poll, no TV pinging, keys in en.json.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { agoKey, unconfirmed, UNCONFIRMED_S, mergeUpdates, active, pending, counts, batchKey, rowCtl } from './tvapp.js';

const en = JSON.parse(readFileSync(new URL('./locales/en.json', import.meta.url), 'utf8'));
const get = (k) => k.split('.').reduce((o, p) => o?.[p], en);
const read = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');
const N = 1_800_000_000;

test('agoKey: never, just now, minutes, hours (to 48 h), days; future = just now', () => {
  assert.deepEqual(agoKey(null, N), ['devices.ago.never', {}]);
  assert.deepEqual(agoKey(0, N), ['devices.ago.never', {}]);
  assert.deepEqual(agoKey(N - 30, N), ['devices.ago.now', {}]);
  assert.deepEqual(agoKey(N + 50, N), ['devices.ago.now', {}]);
  assert.deepEqual(agoKey(N - 60, N), ['devices.ago.min', { n: 1 }]);
  assert.deepEqual(agoKey(N - 3599, N), ['devices.ago.min', { n: 59 }]);
  assert.deepEqual(agoKey(N - 3600, N), ['devices.ago.hour', { n: 1 }]);
  assert.deepEqual(agoKey(N - 47 * 3600, N), ['devices.ago.hour', { n: 47 }]);
  assert.deepEqual(agoKey(N - 3 * 86400, N), ['devices.ago.day', { n: 3 }]);
  for (const k of ['never', 'now', 'min', 'hour', 'day']) assert.equal(typeof get(`devices.ago.${k}`), 'string', k);
});

test('unconfirmed: only with a newer APK or an open update, and > 10 min silent (or never seen)', () => {
  assert.equal(UNCONFIRMED_S, 600);
  const old = N - UNCONFIRMED_S - 1;
  assert.equal(unconfirmed({ app: '1.1', available: '1.1.1', last_seen: old }, N), true);
  assert.equal(unconfirmed({ app: '1.1', available: '1.1.1', last_seen: N - 60 }, N), false, 'recent contact');
  assert.equal(unconfirmed({ app: '1.1', available: '1.1.1', last_seen: N - UNCONFIRMED_S }, N), false, 'edge');
  assert.equal(unconfirmed({ app: '1.1.1', available: null, last_seen: old }, N), false, 'up to date, nothing open');
  assert.equal(unconfirmed({ app: '1.0', available: null, last_seen: null, requested: true }, N), true, 'asked, never seen');
  const run = { state: 'waiting', finished: null };
  assert.equal(unconfirmed({ app: '1.0', available: null, status: run, last_seen: old }, N), true, 'open run');
  const done = { state: 'cancelled', finished: N - 9000, result: 'cancelled' };
  assert.equal(unconfirmed({ app: '1.1.1', available: null, status: done, last_seen: old }, N), false);
  assert.equal(unconfirmed(null, N), false);
  assert.equal(typeof get('devices.unconfirmed'), 'string');
  assert.match(get('devices.unconfirmed'), /Open Zapp TV or wait for it to check in/);
});

test('final states are never in progress: rows, counts, row control, batch line', () => {
  for (const state of ['installed', 'failed', 'cancelled']) {
    for (const st of [{ state, finished: N, result: state }, { state, finished: null }]) {
      assert.equal(active(st), false, state);
      const d = { id: 1, requested: true, status: st, available: '1.1.1', app: '1.1' };
      assert.equal(pending(d), false, state);
      assert.deepEqual(counts([d]), { active: 0, stale: 0 });
      assert.notEqual(rowCtl(d, '1.1.1').kind, 'run', state);
    }
  }
  assert.deepEqual(batchKey({ total: 3, active: 0, stale: 0, installed: 0, failed: 0, cancelled: 3 }), ['devices.upd.batchOk', { m: 3 }]);
  assert.equal(batchKey({ total: 3, active: 0, stale: 0, installed: 1, failed: 0, cancelled: 2 })[0], 'devices.upd.batchOk');
});

test('mergeUpdates: drops rows the server lost, flags new ids, keeps names', () => {
  const list = [{ id: 1, name: 'Onn', app: '1.1' }, { id: 9, name: 'Gone', app: '1.0' }];
  const m = mergeUpdates(list, [{ id: 1, app: '1.1.1', last_seen: N }]);
  assert.deepEqual(m.list, [{ id: 1, name: 'Onn', app: '1.1.1', last_seen: N }]);
  assert.equal(m.fresh, false);
  const r = mergeUpdates(list, [{ id: 1 }, { id: 12 }]);
  assert.equal(r.fresh, true, 're-paired device: reload the full list');
  assert.deepEqual(mergeUpdates(null, null), { list: [], fresh: false });
});

test('UpdateProgress: steps + bar only while a run is open; finished = result line', () => {
  const c = read('./UpdateProgress.svelte');
  const i = c.indexOf('{#if run}');
  assert.ok(i > 0);
  assert.ok(c.indexOf('class="steps"') > i && c.indexOf('role="progressbar"') > i, 'steps and bar inside {#if run}');
  assert.match(c, /const run = \$derived\(active\(st\) \|\| \(d\.requested && !st\)\)/);
});

test('Devices: last seen relative + absolute tooltip, unconfirmed line, report hint, no TV ping, no new timers', () => {
  const dev = read('./Devices.svelte');
  assert.match(dev, /agoKey\(d\.last_seen, nowS\)/);
  assert.match(dev, /title=\{fmt\(d\.last_seen\)\}/);
  assert.match(dev, /\{#if unc\}<small class="unc">\{t\('devices\.unconfirmed'\)\}/);
  assert.match(dev, /t\('devices\.reportHint'\)/);
  assert.match(dev, /mergeUpdates\(list, j(\.devices)?\)/); // 1.1-dev9: whole answer (helper fields)
  assert.match(dev, /stamp\(j\.now\)/);
  assert.ok(!/setInterval\((load|poll|stamp)/.test(dev));
  assert.ok(!/\/api\/device\/(me|app-update)/.test(dev), 'never pings TVs');
  for (const k of dev.matchAll(/t\('(devices\.[\w.]+)'/g)) assert.equal(typeof get(k[1]), 'string', k[1]);
});
