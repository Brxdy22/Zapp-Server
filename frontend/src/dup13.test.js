// node --test frontend/src/dup13.test.js -- 1.1-dev13: Devices row app line vs UpdateProgress green result
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { doneOk, showAppLine } from './tvapp.js';

const row = (state, extra = {}) => ({ id: 1, app: '1.2.1', status: state ? { state, target: '1.2.1', ...extra } : null });

test('doneOk: only the installed state is the final success', () => {
  assert.equal(doneOk({ state: 'installed' }), true);
  assert.equal(doneOk({ state: 'installed', helper: 1, via: 'helper-verified' }), true);
  for (const s of ['requested', 'waiting', 'downloading', 'awaiting-approval', 'awaiting-confirm', 'installing', 'helper-installed', 'failed', 'cancelled'])
    assert.equal(doneOk({ state: s }), false, s);
  assert.equal(doneOk(null), false);
  assert.equal(doneOk(undefined), false);
});

test('app line hidden only when the green result is drawn', () => {
  assert.equal(showAppLine(row('installed'), true), false);
  assert.equal(showAppLine(row('installed', { helper: 1 }), true), false);
  // UpdateProgress not drawn (chunk not loaded yet / TV mode): keep the line
  assert.equal(showAppLine(row('installed'), false), true);
});

test('app line stays for running, failed, cancelled runs and rows without a run', () => {
  for (const s of ['requested', 'waiting', 'permission', 'downloading', 'verifying', 'awaiting-approval', 'awaiting-confirm', 'installing', 'helper-installed', 'failed', 'cancelled'])
    assert.equal(showAppLine(row(s), true), true, s);
  assert.equal(showAppLine(row(null), true), true);
  assert.equal(showAppLine({ id: 2, requested: true }, true), true);
  assert.equal(showAppLine(null, true), true);
});
