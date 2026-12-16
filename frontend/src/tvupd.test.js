// 1.1-dev6 TV app update progress: poll start/stop, steps, bar mode, status/batch/history lines, component wiring.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { STEPS, stepOf, barOf, pollMs, counts, statusKey, histKey, batchKey, active, pending } from './tvapp.js';

const en = JSON.parse(readFileSync(new URL('./locales/en.json', import.meta.url), 'utf8'));
const get = (k) => k.split('.').reduce((o, p) => o?.[p], en);
const read = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');

test('pollMs: 2 s while a TV answers, 30 s for silent ones only, stop when idle or hidden', () => {
  assert.equal(pollMs({ active: 1, stale: 0 }, false), 2000);
  assert.equal(pollMs({ active: 1, stale: 3 }, false), 2000);
  assert.equal(pollMs({ active: 0, stale: 2 }, false), 30000);
  assert.equal(pollMs({ active: 0, stale: 0 }, false), 0);
  assert.equal(pollMs({ active: 5, stale: 0 }, true), 0, 'hidden tab never polls');
  assert.equal(pollMs(null, false), 0);
});

test('counts from rows: asked without run = active, stale runs apart, finished ignored', () => {
  const list = [
    { requested: true, status: null },
    { status: { state: 'downloading', pct: 25 } },
    { status: { state: 'waiting', stale: true } },
    { status: { state: 'installed', finished: 9 } },
    { status: { state: 'failed', finished: 9 } },
    {},
  ];
  assert.deepEqual(counts(list), { active: 2, stale: 1 });
  assert.deepEqual(counts(null), { active: 0, stale: 0 });
  assert.equal(pollMs(counts(list), false), 2000);
  assert.equal(pollMs(counts(list.slice(2)), false), 30000);
  assert.equal(pollMs(counts(list.slice(3)), false), 0);
});

test('active / pending: permission and installing are still under way; finished never', () => {
  for (const s of ['requested', 'waiting', 'permission', 'downloading', 'verifying', 'awaiting-confirm', 'installing'])
    assert.equal(active({ state: s }), true, s);
  assert.equal(active({ state: 'downloading', finished: 5 }), false);
  for (const s of ['installed', 'failed', 'weird']) assert.equal(active({ state: s }), false, s);
  assert.equal(pending({ status: { state: 'permission' } }), true);
});

test('steps: every server state maps to a step; failed shows where it stopped', () => {
  assert.deepEqual(STEPS, ['requested', 'waiting', 'downloading', 'verifying', 'approval', 'confirm', 'installing', 'installed']);
  const m = { requested: 0, waiting: 1, permission: 1, downloading: 2, verifying: 3, 'awaiting-approval': 4, 'awaiting-confirm': 5, installing: 6, installed: 7 };
  for (const [s, i] of Object.entries(m)) assert.equal(stepOf({ state: s }), i, s);
  assert.equal(stepOf({ state: 'failed', last: 'verifying' }), 3);
  assert.equal(stepOf({ state: 'failed', last: null }), -1);
  assert.equal(stepOf(null), -1);
  for (const s of STEPS) assert.equal(typeof get(`devices.upd.steps.${s}`), 'string', s);
});

test('bar: determinate only with a pct, indeterminate while working, still when silent or waiting on the user', () => {
  assert.deepEqual(barOf({ state: 'downloading', pct: 50 }), { mode: 'det', pct: 50 });
  assert.deepEqual(barOf({ state: 'downloading', pct: 0 }), { mode: 'det', pct: 0 });
  assert.deepEqual(barOf({ state: 'downloading', pct: 140 }), { mode: 'det', pct: 100 });
  assert.equal(barOf({ state: 'downloading', pct: null }).mode, 'ind');
  for (const s of ['waiting', 'verifying', 'awaiting-confirm', 'installing']) assert.equal(barOf({ state: s }).mode, 'ind', s);
  for (const s of ['requested', 'permission']) assert.equal(barOf({ state: s }).mode, 'idle', s);
  assert.equal(barOf({ state: 'downloading', pct: 50, stale: true }).mode, 'idle');
  assert.deepEqual(barOf({ state: 'installed' }), { mode: 'done', pct: 100 });
  assert.equal(barOf({ state: 'failed' }).mode, 'fail');
  assert.equal(barOf(null).mode, 'idle');
});

test('status lines: no response (not failed) for silent runs, new steps, every key in en.json', () => {
  const cases = [
    [{ status: { state: 'waiting' } }, 'devices.upd.waiting'],
    [{ status: { state: 'permission' } }, 'devices.upd.permission'],
    [{ status: { state: 'installing' } }, 'devices.upd.installing'],
    [{ status: { state: 'requested' } }, 'devices.upd.requested'],
    [{ status: { state: 'downloading', pct: 25, stale: true } }, 'devices.upd.noResponse'],
    [{ status: { state: 'failed', stale: true, finished: 3, detail: 'x' } }, 'devices.upd.failedWhy'],
  ];
  for (const [d, k] of cases) {
    assert.equal(statusKey(d)[0], k);
    assert.equal(typeof get(k), 'string', k);
  }
  assert.deepEqual(histKey({ result: 'installed', target: '1.1' }), ['devices.upd.histOk', { v: '1.1' }]);
  assert.deepEqual(histKey({ result: 'failed', target: '1.1', detail: 'declined on the TV' }), ['devices.upd.histFail', { v: '1.1', detail: 'declined on the TV' }]);
  for (const k of ['histOk', 'histFail', 'retry', 'retryHint', 'progress', 'failedAt', 'histTitle', 'noResponse']) assert.equal(typeof get(`devices.upd.${k}`), 'string', k);
});

test('Update all line: n of m while running, summary after', () => {
  assert.equal(batchKey(null), null);
  assert.equal(batchKey({ total: 0 }), null);
  assert.deepEqual(batchKey({ total: 3, active: 1, stale: 1, installed: 1, failed: 0 }), ['devices.upd.batchRun', { n: 1, m: 3, failed: 0 }]);
  assert.deepEqual(batchKey({ total: 3, active: 0, stale: 0, installed: 2, failed: 1 }), ['devices.upd.batchFail', { ok: 2, m: 3, failed: 1 }]);
  assert.deepEqual(batchKey({ total: 2, active: 0, stale: 0, installed: 2, failed: 0 }), ['devices.upd.batchOk', { m: 2 }]);
  for (const k of ['batchRun', 'batchFail', 'batchOk']) assert.equal(typeof get(`devices.upd.${k}`), 'string', k);
});

test('component: progressbar a11y, icon + text, Retry, no timers, lazy, never on TV', () => {
  const c = read('./UpdateProgress.svelte');
  assert.match(c, /role="progressbar"/);
  assert.match(c, /aria-valuenow=\{bar\.mode === 'det' \? bar\.pct : undefined\}/); // dev8: the bar shows only while a run is open
  assert.match(c, /aria-valuetext=\{line\}/);
  assert.match(c, /aria-valuemin="0" aria-valuemax="100"/);
  assert.match(c, /\{#if ok\}<svg[^>]*aria-hidden="true"/);
  assert.match(c, /onclick=\{onretry\}>\{t\('devices\.upd\.retry'\)\}/);
  assert.match(c, /prefers-reduced-motion/);
  assert.ok(!/setInterval|setTimeout|fetch\(/.test(c), 'display only');
  for (const k of c.matchAll(/t\('(devices\.upd\.[\w.]+)'/g)) assert.equal(typeof get(k[1]), 'string', k[1]);
  const dev = read('./Devices.svelte');
  assert.match(dev, /import\('\.\/UpdateProgress\.svelte'\)/);
  assert.ok(!/^\s*import .*UpdateProgress/m.test(dev), 'lazy chunk, not a static import');
  assert.match(dev, /fetch\('\/api\/devices\/updates', \{ cache: 'no-store' \}\)/);
  assert.match(dev, /classList\.contains\('tv'\)/);
  assert.match(dev, /upShown = !!UP && !TVM/); // 1.1-dev13: one flag for UpdateProgress + the app line
  assert.match(dev, /\{#if upShown\}<UP /);
  assert.match(dev, /document\.hidden \? clearTimeout\(pollT\) : \(stamp\(\), schedule\(true\)\)/);
  assert.ok(!/setInterval\((load|poll)/.test(dev));
});
