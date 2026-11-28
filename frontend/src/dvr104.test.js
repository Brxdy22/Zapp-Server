// node --test frontend/src/dvr104.test.js : dev104 DVR S8 disk guard: the 409 disk_low detection, GB text, the low
// flag (Recordings header, Server tab line), the disk dialog's state (Cancel first, Back = Cancel, Record anyway
// only from its button) and the wiring (confirm_disk re-send, Extend toast, strings).
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { DEFAULT_FOCUS, dlgInit, dlgStep, isDiskLow, diskInfo, diskWarn, fmtGb } from './dvrcore.js';
import { dvrLine } from './dvrline.js';

const read = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');

test('disk_low detection and text', () => {
  assert.equal(isDiskLow({ status: 409, d: { error: 'disk_low', free_gb: 12.3, min_gb: 20 } }), true);
  assert.equal(isDiskLow({ status: 409, d: { error: 'slot conflict', conflict: {} } }), false);
  assert.equal(isDiskLow({ status: 200, d: { error: 'disk_low' } }), false);
  assert.equal(isDiskLow(null), false);
  assert.deepEqual(diskInfo({ free_gb: 12.34, min_gb: 20 }), { free: '12.3', min: '20' });
  assert.deepEqual(diskInfo({}), { free: '–', min: '–' });
  assert.deepEqual([fmtGb(317.4), fmtGb(5), fmtGb(null)], ['317', '5.0', '–']);
});

test('low flag: status / recordings body, old server never low', () => {
  assert.equal(diskWarn({ free_gb: 30, low: true }), true);
  assert.equal(diskWarn({ free_gb: 30, low: false }), false);
  assert.equal(diskWarn({ free_gb: 30 }), false); // dev103 server: no flag
  assert.equal(diskWarn(null), false);
  assert.deepEqual(dvrLine({ count: 2, free_gb: 30, low: true }), { count: 2, gb: '30.0', low: true });
  assert.equal(dvrLine({ count: 2, free_gb: 300 }).low, false);
});

test('disk dialog: Cancel first, Back = Cancel, only Record anyway records', () => {
  assert.equal(DEFAULT_FOCUS.disk, 'cancel');
  const s = dlgInit('disk', { free: '9.0', min: '20' }, 0);
  assert.deepEqual([s.focus, s.done, s.left], ['cancel', null, null]);
  assert.equal(dlgStep(s, 'close').done, 'cancel');
  assert.equal(dlgStep(s, 'answer', 'cancel').done, 'cancel');
  assert.equal(dlgStep(s, 'answer', 'allow').done, null); // not a disk choice
  assert.equal(dlgStep(s, 'tick', Date.now()), s); // no countdown
  const done = dlgStep(s, 'answer', 'record');
  assert.equal(done.done, 'record');
  assert.equal(dlgStep(done, 'answer', 'cancel').done, 'record'); // finished: late presses ignored
});

test('wiring: dialog, re-send with confirm_disk, extend toast, strings', () => {
  const dlg = read('./DvrDialog.svelte');
  assert.match(dlg, /d\.kind === 'disk'/);
  assert.match(dlg, /createRule\(\{ \.\.\.d\.data\.rule, confirm_disk: true \}\)/);
  assert.match(dlg, /record\(\{ \.\.\.d\.data\.body, title: d\.data\.title, confirm_disk: true \}\)/);
  const dv = read('./dvr.svelte.js');
  assert.match(dv, /openDlg\('disk'/);
  assert.match(dv, /'dvr\.toast\.extendDisk'/);
  assert.match(read('./dvrrules.js'), /openDlg\('disk'/);
  assert.match(read('./Recordings.svelte'), /recs\.lowDisk/);
  assert.match(read('./Dashboard.svelte'), /dash\.dvrLow/);
  const en = JSON.parse(read('./locales/en.json'));
  assert.equal(en.dvr.disk.text, 'Only {free} GB free (minimum {min} GB). Record anyway?');
  assert.ok(en.dvr.toast.extendDisk.includes('{free}'));
  assert.equal(en.recs.lowDisk, 'Low disk: {gb} GB free');
  assert.ok(en.dash.dvrLow);
});
