// node --test frontend/src/dvr100.test.js : dev100 DVR S5 Recordings page: grouping / order, progress, sizes,
// optimistic edits, which actions a card offers, 50 rows fast, the page wiring (nav, kids, lazy, delete confirm
// focus) and its strings.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { group, progressOf, fmtSize, fmtMaker, applyEdit, canDelete, canCancel, canStop, CAP } from './reclist.js';

const read = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');
const NOW = 1_800_000_000;
const ST = ['completed', 'stopped', 'recording', 'scheduled', 'interrupted', 'failed'];
const rows = (n) =>
  Array.from({ length: n }, (_, i) => ({
    id: i + 1,
    ch: 1 + (i % 7),
    title: `Show ${i}`,
    sub: i % 2 ? 'Part 1' : '',
    start: NOW - 86400 + i * 600,
    end: NOW - 86400 + i * 600 + 1800 + (ST[i % 6] === 'recording' ? 86400 : 0) + (ST[i % 6] === 'scheduled' ? 172800 : 0),
    status: ST[i % 6],
    poster: i % 3 ? `/api/logo/${i}` : null,
    progress: 0.5,
    size: 1e9 + i,
    kid_ok: i % 5 === 0,
    play: true,
  }));

test('group: in progress oldest first, recorded newest first, scheduled soonest first', () => {
  const g = group(rows(12));
  assert.deepEqual(g.live.map((x) => x.status), ['recording', 'recording']);
  assert.ok(g.live[0].start < g.live[1].start);
  assert.ok(g.done.every((x) => !['recording', 'scheduled'].includes(x.status)));
  assert.ok(g.done[0].start > g.done.at(-1).start);
  assert.ok(g.sched[0].start < g.sched.at(-1).start);
  assert.equal(g.live.length + g.done.length + g.sched.length, 12);
  assert.deepEqual(group(null), { live: [], done: [], sched: [] });
  assert.equal(CAP, 50);
});

test('progress, sizes, time line', () => {
  const it = { status: 'recording', start: NOW - 600, end: NOW + 600 };
  assert.equal(progressOf(it, NOW * 1000), 0.5);
  assert.equal(progressOf({ ...it, status: 'completed' }, 0), 1);
  assert.equal(progressOf(it, (NOW + 9999) * 1000), 1);
  assert.equal(fmtSize(0), '');
  assert.equal(fmtSize(830e6), '830 MB');
  assert.equal(fmtSize(1.24e9), '1.2 GB');
  assert.equal(fmtSize(25e9), '25 GB');
  const w = fmtMaker('en-GB')({ start: NOW, end: NOW + 5400 });
  assert.equal(w.mins, 90);
  assert.match(w.span, /^\d\d:\d\d - \d\d:\d\d$/);
});

test('card actions: stop + extend in progress, cancel scheduled, delete finished / failed only', () => {
  assert.ok(canStop({ status: 'recording' }) && !canDelete({ status: 'recording' }) && !canCancel({ status: 'recording' }));
  assert.ok(canCancel({ status: 'scheduled' }) && !canDelete({ status: 'scheduled' }));
  for (const s of ['completed', 'stopped', 'interrupted', 'failed']) assert.ok(canDelete({ status: s }), s);
});

test('optimistic edits never touch other rows', () => {
  const l = rows(4);
  assert.deepEqual(applyEdit(l, 2, 'gone').map((x) => x.id), [1, 3, 4]);
  const s = applyEdit(l, 3, 'stop');
  assert.equal(s[2].status, 'stopped');
  assert.equal(s[0], l[0]);
  assert.equal(applyEdit(l, 3, 'extend', 30)[2].end, l[2].end + 1800);
  assert.equal(applyEdit(l, 1, 'kid', false)[0].kid_ok, false);
});

test('50 recordings: grouping + text for every card well under the 300 ms page budget', () => {
  const l = rows(50);
  const fmt = fmtMaker('en');
  const t = performance.now();
  for (let k = 0; k < 20; k++) {
    const g = group(l);
    for (const it of [...g.live, ...g.done, ...g.sched]) (fmt(it), fmtSize(it.size), progressOf(it, NOW * 1000));
  }
  const ms = (performance.now() - t) / 20;
  assert.ok(ms < 10, `${ms.toFixed(2)} ms`);
});

test('wiring: nav entry (kids only with a kid OK recording), lazy page + strings, actions via dvr.svelte.js', () => {
  const a = read('./App.svelte');
  assert.match(a, /\{ id: 'recordings', key: 'recordings'/);
  assert.match(a, /n\.id !== 'recordings' \|\| kidRecs/);
  assert.match(a, /kidRecs = !!d\?\.items\?\.length/);
  assert.match(a, /lazy\(import\('\.\/Recordings\.svelte'\), 'recs'\)/);
  const d = read('./dvr.svelte.js');
  assert.match(d, /export const deleteRec = \(id\) =>/);
  assert.match(d, /call\('PATCH', `\/api\/dvr\/\$\{id\}\/kid`, \{ kid_ok: !!on \}\)/);
  const r = read('./Recordings.svelte');
  assert.match(r, /fetch\('\/api\/dvr\/recordings'\)/);
  assert.match(r, /querySelector\('\[data-k="cancel"\]'\)\?\.focus/); // delete confirm: default focus Cancel
  assert.match(r, /role="alertdialog" aria-modal="true"/);
  assert.match(r, /\{#if !KID\}/); // kids: Play only
  assert.match(r, /loading="lazy"/);
  assert.match(r, /aspect-ratio: 16 \/ 9/);
  assert.match(r, /prefers-reduced-motion: reduce/);
  assert.doesNotMatch(read('./dvrcore.js'), /reclist/); // page logic stays out of the main bundle
});

test('strings', () => {
  const en = JSON.parse(read('./locales/en.json'));
  assert.ok(en.app.nav.recordings && en.dvr.toast.deleted && en.dvr.toast.kidOn && en.dvr.toast.kidOff);
  for (const k of ['title', 'live', 'done', 'sched', 'more', 'empty', 'emptyKid', 'delTitle', 'delText', 'delYes', 'play', 'stop', 'cancel', 'delete', 'extend', 'kid', 'nofile'])
    assert.ok(en.recs[k], k);
  for (const s of ['recording', 'completed', 'stopped', 'interrupted', 'failed', 'scheduled', 'unknown']) assert.ok(en.recs.st[s], s);
  assert.ok(en.recs.head.one && en.recs.head.other);
});
