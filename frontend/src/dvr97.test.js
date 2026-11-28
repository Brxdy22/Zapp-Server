// node --test frontend/src/dvr97.test.js : dev97 DVR S3 pure helpers (markers, ask timing, dialog state machine)
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  parseMarks, marksOfItems, indexMarks, markFor, markAt, asksDue, asksWait, asksFor, secsLeft, dlgInit, dlgStep,
  conflictText, DEFAULT_FOCUS, SOON, LATE,
} from './dvrcore.js';

const S = 1_800_000_000; // Unix s
const MS = S * 1000;

test('markers header: parse, junk, absent', () => {
  assert.equal(parseMarks(null), null);
  assert.equal(parseMarks(''), null);
  assert.equal(parseMarks('{bad'), null);
  assert.equal(parseMarks('{"a":1}'), null);
  assert.deepEqual(parseMarks('[]'), []);
  const m = parseMarks(JSON.stringify([[3, S, S + 1800, 9, 1], [3, S, S, 10, 0], ['x', 1, 2, 3, 0], [4, S, S + 60, 11]]));
  assert.deepEqual(m, [{ ch: 3, s: MS, e: MS + 1800e3, id: 9, rec: true }, { ch: 4, s: MS, e: MS + 60e3, id: 11, rec: false }]);
  const it = marksOfItems([{ id: 1, ch: 3, start: S, end: S + 60, status: 'scheduled', title: 'A' }, { id: 2, ch: 3, start: S, end: S + 60, status: 'completed' }]);
  assert.deepEqual(it.map((x) => x.id), [1]);
});

test('marker lookup: overlap, boundaries, live now', () => {
  const idx = indexMarks([
    { ch: 1, s: MS + 600e3, e: MS + 1800e3, id: 5, rec: false }, // live record from mid-show
    { ch: 1, s: MS - 3600e3, e: MS - 1800e3, id: 4, rec: false },
    { ch: 2, s: MS, e: MS + 1800e3, id: 6, rec: true },
  ]);
  assert.equal(markFor(idx, 1, MS, MS + 1800e3)?.id, 5); // cell covered from 10 min in
  assert.equal(markFor(idx, 1, MS + 1800e3, MS + 3600e3), null); // touches the end only
  assert.equal(markFor(idx, 1, MS + 1770e3, MS + 1830e3), null); // 30 s of a 60 s cell: not marked
  assert.equal(markFor(idx, 1, MS - 3600e3, MS - 1800e3)?.id, 4);
  assert.equal(markFor(idx, 9, MS, MS + 60e3), null);
  assert.equal(markFor(new Map(), 1, MS, MS + 1), null);
  assert.equal(markAt(idx, 2, MS + 5)?.id, 6);
  assert.equal(markAt(idx, 2, MS + 1800e3), null);
  // perf: 2000 cells against 200 marks well under a frame
  const big = indexMarks(Array.from({ length: 200 }, (_, i) => ({ ch: i % 40, s: MS + i * 60e3, e: MS + i * 60e3 + 1800e3, id: i + 1 })));
  const t0 = performance.now();
  for (let k = 0; k < 2000; k++) markFor(big, k % 50, MS + k * 30e3, MS + k * 30e3 + 1800e3);
  assert.ok(performance.now() - t0 < 16, 'markFor too slow');
});

test('ask reads: only near a scheduled start, no timer when nothing is scheduled', () => {
  const now = MS;
  assert.equal(asksDue([], now), false);
  assert.equal(asksWait([], now), Infinity);
  const far = [{ s: now + 3600e3, rec: false }];
  assert.equal(asksDue(far, now), false);
  assert.equal(asksWait(far, now), 3600e3 - SOON);
  const near = [{ s: now + 120e3, rec: false }];
  assert.equal(asksDue(near, now), true);
  assert.equal(asksWait(near, now), 0);
  assert.equal(asksDue([{ s: now - LATE - 1, rec: false }], now), false); // long started
  assert.equal(asksWait([{ s: now - LATE - 1, rec: false }], now), Infinity);
  assert.equal(asksDue([{ s: now + 60e3, rec: true }], now), false); // already recording: nothing to ask
});

test('asks shown only on a player playing an asked channel', () => {
  const asks = [{ rec: 1, victims: [20] }, { rec: 2, victims: [30] }, { rec: 'x', victims: [20] }];
  assert.deepEqual(asksFor(asks, [20, null, 40]).map((a) => a.rec), [1]);
  assert.deepEqual(asksFor(asks, [null]), []);
  assert.deepEqual(asksFor(null, [20]), []);
});

test('dialog: default focus Cancel / Skip, countdown, timeout never allows', () => {
  assert.deepEqual(DEFAULT_FOCUS, { conflict: 'cancel', ask: 'skip', series: 'cancel', disk: 'cancel' }); // dev103: series, dev104: disk
  const c = dlgInit('conflict', { conflict: { overlaps: [1, 2] } }, MS);
  assert.equal(c.focus, 'cancel');
  assert.equal(dlgStep(c, 'close').done, 'cancel'); // Esc / Back
  assert.equal(dlgStep(c, 'answer', 'record').done, 'record');
  assert.equal(dlgStep(c, 'answer', 'allow').done, null); // not a conflict choice
  assert.equal(dlgStep(c, 'tick', MS + 999e3).done, null); // no countdown on the conflict dialog
  let a = dlgInit('ask', { rec: 1, expires: S + 60 }, MS);
  assert.equal(a.focus, 'skip');
  assert.equal(a.left, 60);
  a = dlgStep(a, 'tick', MS + 30_500);
  assert.equal(a.left, 30);
  assert.equal(secsLeft(S + 60, MS + 59_001), 1);
  const out = dlgStep(a, 'tick', MS + 60_000);
  assert.equal(out.done, 'timeout');
  assert.notEqual(out.done, 'allow');
  assert.equal(dlgStep(out, 'answer', 'allow').done, 'timeout'); // finished: a late press changes nothing
  assert.equal(dlgStep(dlgInit('ask', { expires: S + 60 }, MS), 'close').done, 'skip');
  assert.equal(dlgStep(dlgInit('ask', { expires: S + 60 }, MS), 'answer', 'record').done, null);
});

test('conflict text: recordings already there, else slots in use', () => {
  assert.deepEqual(conflictText({ overlaps: [4, 5], used: 2 }), { kind: 'recs', n: 2 });
  assert.deepEqual(conflictText({ overlaps: [], used: 2 }), { kind: 'full', n: 2 });
  assert.deepEqual(conflictText(null), { kind: 'full', n: 0 });
});

test('dialog source: default focus from DEFAULT_FOCUS, safe button first, no auto allow, lazy chunk', () => {
  const src = readFileSync(new URL('./DvrDialog.svelte', import.meta.url), 'utf8');
  assert.match(src, /data-k="\$\{st\.focus\}"/); // focus = dlgInit focus = DEFAULT_FOCUS
  assert.ok(src.indexOf('data-k="cancel"') < src.indexOf('data-k="record"'));
  assert.ok(src.indexOf('data-k="skip"') < src.indexOf('data-k="allow"'));
  assert.equal((src.match(/answerAsk\(/g) || []).length, 1); // the one call, from finish() (a button choice)
  assert.match(src, /st\.done === 'timeout'\) closeDlg\(\)/);
  assert.match(src, /aria-modal="true"/);
  const app = readFileSync(new URL('./App.svelte', import.meta.url), 'utf8');
  assert.match(app, /import\('\.\/DvrDialog\.svelte'\)/);
  assert.doesNotMatch(app, /import DvrDialog/);
  const dv = readFileSync(new URL('./dvr.svelte.js', import.meta.url), 'utf8');
  assert.equal((dv.match(/answer: choice/g) || []).length, 2); // allow only ever from the button choice
  assert.doesNotMatch(dv, /answer: 'allow'/);
});
