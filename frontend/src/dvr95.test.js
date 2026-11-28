import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { DVR_EVERY, dvrDue, dvrLine } from './dvrline.js';

test('dvrDue: first call, then at most every DVR_EVERY ms', () => {
  assert.equal(dvrDue(0, 1000), true);
  assert.equal(dvrDue(1000, 1000 + DVR_EVERY - 1), false);
  assert.equal(dvrDue(1000, 1000 + DVR_EVERY), true);
  assert.ok(DVR_EVERY >= 3000); // never faster than the Server tab sampler
});

test('dvrLine: count + GB, junk -> null', () => {
  assert.deepEqual(dvrLine({ count: 3, recording: 1, scheduled: 2, free_gb: 317.4 }), { count: 3, gb: '317', low: false }); // dev104: low flag
  assert.deepEqual(dvrLine({ count: 0, free_gb: 12.25 }), { count: 0, gb: '12.3', low: false });
  assert.deepEqual(dvrLine({ count: 1, free_gb: null }), { count: 1, gb: '–', low: false });
  for (const bad of [null, undefined, 'x', {}, { error: 'kid' }, { count: '2' }]) assert.equal(dvrLine(bad), null);
});

test('en.json has the dash.dvr plural', () => {
  const en = JSON.parse(readFileSync(new URL('./locales/en.json', import.meta.url)));
  const d = en.dash.dvr;
  assert.match(d.one, /\{n\}.*\{gb\}/);
  assert.match(d.other, /\{n\}.*\{gb\}/);
});
