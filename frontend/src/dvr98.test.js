// node --test frontend/src/dvr98.test.js : dev98 DVR fix (first Record / Stop click showed nothing -> duplicates):
// optimistic marks, in-flight guard keys, channel id matching, toast host (full screen too).
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { markOfItem, marksOfItems, indexMarks, markFor, markAt, applyPend, prunePend, busyKey, PEND_MS } from './dvrcore.js';

const S = 1_800_000_000;
const MS = S * 1000;
const read = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');

test('POST answer item -> mark at once (recording now, scheduled later), inactive -> none', () => {
  // the shape /api/dvr/record answers (dvr.normalize of the fresh Dispatcharr row: no status yet -> recording)
  const it = { id: 7, ch: 54315, title: 'News', sub: '', start: S, end: S + 3600, status: 'recording', poster: null, progress: 0, size: null, series: null, kid_ok: false };
  assert.deepEqual(markOfItem(it), { ch: 54315, s: MS, e: MS + 3600e3, id: 7, rec: true, title: 'News' });
  assert.equal(markOfItem({ ...it, status: 'scheduled' }).rec, false);
  for (const st of ['stopped', 'completed', 'unknown', 'failed']) assert.equal(markOfItem({ ...it, status: st }), null);
  assert.equal(markOfItem(null), null);
  assert.equal(markOfItem({ ...it, end: S }), null);
});

test('optimistic marks: a new row shows before the list has it, a stopped one hides, pending expires', () => {
  const now = MS;
  const pend = { add: new Map(), gone: new Map() };
  const m = { ch: 3, s: MS, e: MS + 1800e3, id: 9, rec: true, title: 'A' };
  pend.add.set(9, { ...m, until: now + PEND_MS });
  // list read right after the write that does not list it yet (row status lagging): still shown
  let out = applyPend([], pend, now);
  assert.deepEqual(out.map((x) => x.id), [9]);
  assert.equal(markAt(indexMarks(out), 3, now + 1)?.id, 9); // live player: Stop at once
  // list has it now: no double
  out = applyPend([m], pend, now);
  assert.equal(out.length, 1);
  // stop: hidden at once though a (slightly old) guide header still lists it as recording
  pend.add.delete(9);
  pend.gone.set(9, { until: now + PEND_MS });
  out = applyPend([m], pend, now);
  assert.deepEqual(out, []);
  assert.equal(markAt(indexMarks(out), 3, now + 1), null); // live player: Record again, not a dead Stop
  // extend: the new end shows before the list has it
  const p2 = { add: new Map([[9, { ...m, e: m.e + 1800e3, until: now + PEND_MS }]]), gone: new Map() };
  assert.equal(applyPend([m], p2, now)[0].e, m.e + 1800e3);
  // expiry: the server list alone counts again
  assert.equal(prunePend(pend, now + PEND_MS + 1), false);
  assert.deepEqual(applyPend([m], pend, now + PEND_MS + 1).map((x) => x.id), [9]);
});

test('in-flight keys: one per programme / live channel / recording id', () => {
  assert.equal(busyKey({ ch: 3, start: S }), `ch:3:${S}`);
  assert.equal(busyKey({ ch: '3', start: S }), busyKey({ ch: 3, start: S }));
  assert.equal(busyKey({ ch: 3 }), 'ch:3:now'); // live Record (server: now to programme end)
  assert.notEqual(busyKey({ ch: 3, start: S }), busyKey({ ch: 3, start: S + 1800 }));
  assert.equal(busyKey({ id: 4 }), 'id:4');
});

test('channel ids: recordings ch (Dispatcharr id) matches guide / tile ids, string or number', () => {
  const idx = indexMarks(marksOfItems([{ id: 1, ch: 54315, start: S, end: S + 3600, status: 'recording' }]));
  assert.equal(markFor(idx, 54315, MS, MS + 1800e3)?.id, 1);
  assert.equal(markFor(idx, '54315', MS, MS + 1800e3)?.id, 1);
  assert.equal(markAt(idx, '54315', MS + 5)?.id, 1);
  assert.equal(markAt(indexMarks([{ ch: '8', s: MS, e: MS + 60e3, id: 2 }]), 8, MS + 1)?.id, 2);
});

test('dvr.svelte.js: guard before network, optimistic add / gone, existing answer, no fetch per cell', () => {
  const dv = read('./dvr.svelte.js');
  const g = dv.slice(dv.indexOf('async function guarded'));
  assert.ok(g.indexOf("flash('dvr.toast.saving')") < g.indexOf('busy.has(key)'), 'a click always answers at once');
  assert.match(g, /if \(busy\.has\(key\)\) return 'busy';/);
  assert.match(dv, /export function record\(body\) \{[\s\S]*?guarded\(busyKey\(b\)/);
  for (const f of ['stopRec', 'cancelRec', 'extendRec']) assert.match(dv, new RegExp(`export const ${f} = [\\s\\S]*?guarded\\(busyKey\\(\\{ id \\}\\)`));
  assert.match(dv, /pendAdd\(markOfItem\(it\)\)/);
  assert.match(dv, /pendGone\(id\)/);
  assert.match(dv, /existing \? 'dvr\.toast\.already'/);
  assert.match(dv, /function set\(m\) \{\s*base = m;\s*show\(\);/); // guide header + list both go through pending
  const en = JSON.parse(read('./locales/en.json'));
  for (const k of ['saving', 'already', 'scheduled', 'stopped', 'cancelled', 'extended', 'failed']) assert.ok(en.dvr.toast[k], k);
});

test('toast: rendered once in App inside a host that follows a full-screen player stage', () => {
  const app = read('./App.svelte');
  assert.match(app, /<div class="dvrhost" use:fsHost>\{#if DV\.msg\}<div class="dvrmsg" role="status">/);
  assert.equal(app.match(/class="dvrmsg"/g).length, 1);
  assert.match(app, /\.dvrhost \{\s*display: contents;/);
  const z = +app.match(/\.dvrmsg \{[^}]*z-index: (\d+)/)[1];
  assert.ok(z > 1000, 'over players (50), guide (50) and dialogs');
  const dv = read('./dvr.svelte.js');
  const fs = dv.slice(dv.indexOf('export function fsHost'));
  assert.match(fs, /document\.fullscreenElement/);
  assert.match(fs, /f\.tagName !== 'VIDEO'/);
  assert.match(fs, /removeEventListener\('fullscreenchange'/);
  // the Toolbox disables its DVR buttons while that write is on its way
  const tb = read('./Toolbox.svelte');
  assert.equal(tb.match(/disabled=\{isBusy\(/g).length, 4);
});
