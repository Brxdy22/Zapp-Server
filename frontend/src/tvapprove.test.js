// node --test: 1.1-dev7 approve the TV app install from Zapp + the always-visible per-TV control (tvapp.js).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { STEPS, stepOf, barOf, statusKey, histKey, batchKey, active, pending, counts, needsApproval, approvalCount, rowCtl, APPROVE_MODES } from './tvapp.js';

const en = JSON.parse(readFileSync(new URL('./locales/en.json', import.meta.url), 'utf8'));
const get = (k) => k.split('.').reduce((o, p) => o?.[p], en);
const read = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');
const wait = (x = {}) => ({ id: 1, name: 'Den', app: '1.1', available: '1.1.1', requested: true, status: { state: 'awaiting-approval', target: '1.1.1', ...x } });

test('awaiting-approval: active, its own step between Verifying and Confirm on TV, counted for the 2 s poll', () => {
  assert.equal(active({ state: 'awaiting-approval' }), true);
  assert.equal(STEPS.indexOf('approval'), STEPS.indexOf('verifying') + 1);
  assert.equal(STEPS.indexOf('confirm'), STEPS.indexOf('approval') + 1);
  assert.equal(STEPS[stepOf({ state: 'awaiting-approval' })], 'approval');
  assert.equal(get('devices.upd.steps.approval').length > 0, true);
  assert.deepEqual(counts([wait()]), { active: 1, stale: 0 });
  assert.deepEqual(barOf({ state: 'awaiting-approval' }), { mode: 'det', pct: 100 });
  assert.equal(barOf({ state: 'awaiting-approval', approved: true }).mode, 'ind');
});

test('approval lines + cancelled run', () => {
  assert.deepEqual(statusKey(wait()), ['devices.upd.approval', {}]);
  assert.deepEqual(statusKey(wait({ approved: true })), ['devices.upd.approvedGo', {}]);
  assert.deepEqual(statusKey({ status: { state: 'cancelled', finished: 5 } }), ['devices.upd.cancelled', {}]);
  assert.equal(active({ state: 'cancelled', finished: 5 }), false);
  assert.equal(stepOf({ state: 'cancelled', last: 'awaiting-approval' }), 4);
  assert.equal(barOf({ state: 'cancelled' }).mode, 'idle');
  assert.deepEqual(histKey({ result: 'cancelled', target: '1.1.1' }), ['devices.upd.histCancel', { v: '1.1.1' }]);
  assert.deepEqual(batchKey({ total: 2, active: 0, stale: 0, installed: 1, failed: 0, cancelled: 1 }), ['devices.upd.batchOk', { m: 2 }]);
  assert.deepEqual(batchKey({ total: 3, active: 1, stale: 0, installed: 1, failed: 0, cancelled: 1 }), ['devices.upd.batchRun', { n: 2, m: 3, failed: 0 }]);
  for (const k of ['approval', 'approvedGo', 'cancelled', 'histCancel', 'ready', 'approve', 'approveAll', 'cancel', 'alsoTv', 'updateTo', 'upToDate', 'noStore', 'unknownApp', 'installedApp'])
    assert.equal(typeof get(`devices.upd.${k}`), 'string', k);
});

test('needsApproval: only while waiting, not approved, approval on', () => {
  assert.equal(needsApproval(wait()), true);
  assert.equal(needsApproval(wait(), 'off'), false);
  assert.equal(needsApproval(wait({ approved: true })), false);
  assert.equal(needsApproval(wait({ finished: 9 })), false);
  assert.equal(needsApproval({ status: { state: 'verifying' } }), false);
  assert.equal(needsApproval(null), false);
  assert.equal(approvalCount([wait(), wait(), { status: { state: 'downloading' } }]), 2);
  assert.equal(approvalCount(null), 0);
  assert.deepEqual(APPROVE_MODES, ['on', 'off']);
});

test('per-TV control is always there: update / up to date / no APK / unknown / running', () => {
  assert.deepEqual(rowCtl({ app: '1.1', available: '1.1.1' }, '1.1.1'), { kind: 'update', v: '1.1.1' });
  assert.deepEqual(rowCtl({ app: '1.1.1', available: null }, '1.1.1'), { kind: 'uptodate', v: '1.1.1' });
  assert.deepEqual(rowCtl({ app: '1.1', available: null }, null), { kind: 'nostore', v: '' });
  assert.deepEqual(rowCtl({ app: null, available: null }, '1.1.1'), { kind: 'unknown', v: '1.1.1' });
  assert.equal(rowCtl(wait(), '1.1.1').kind, 'run');
  assert.equal(rowCtl({ app: '1.1', available: '1.1.1', requested: true, status: null }, '1.1.1').kind, 'run');
  // finished run: the control is back (Update again after a failure / cancel)
  assert.equal(rowCtl({ app: '1.1', available: '1.1.1', status: { state: 'failed', finished: 3 } }, '1.1.1').kind, 'update');
  assert.equal(pending({ app: '1.1', available: '1.1.1', status: { state: 'cancelled', finished: 3 } }), false);
});

test('Devices.svelte: per-row control on every row, Approve / Cancel / Approve all, no new timers, i18n keys exist', () => {
  const dev = read('./Devices.svelte');
  assert.match(dev, /rowCtl\(d, stored\)/);
  assert.match(dev, /`\/api\/devices\/\$\{id\}\/\$\{act\}`/);
  assert.match(dev, /'\/api\/devices\/approve-all'/);
  assert.match(dev, /aria-live="polite"/);
  assert.ok(!/setInterval\((load|poll)/.test(dev));
  for (const k of dev.matchAll(/t\('(devices\.upd\.[\w.]+)'/g)) assert.equal(typeof get(k[1]), 'string', k[1]);
  const tv = read('./TvAppSettings.svelte');
  assert.match(tv, /tvAppApprove/);
  for (const k of tv.matchAll(/t\('(tvapp\.[\w.]+)'/g)) assert.equal(typeof get(k[1]), 'string', k[1]);
});
