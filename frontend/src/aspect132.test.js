import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { NativeVideo, aspNative, aspOf } from './nativeplay.js';
import { liveOpen } from './livenp.js';
import { MODES } from './aspect.js';

// dev132 (APK 0.9.4 = npVer 8): the TV app draws the picture shape itself. Bridge: cmd aspect {m: <aspect.js mode id>}
// and open.aspect, VOD and live. Older apps (0.9.3 = npVer 7) answer an unknown command with an error (= a
// playback error here): they never get the command or the field.
const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');

function rig() {
  const sent = [];
  const app = { np: (j) => (sent.push(JSON.parse(j)), '{"ok":true}') };
  const win = {};
  const v = new NativeVideo(app, { now: () => 1000, wall: () => 1764700000000, doc: null, win });
  const ev = (o) => win.zappNP.ev(JSON.stringify({ id: v.id, ...o }));
  return { v, ev, sent };
}
const P = '/api/vod/movies/1/play?mode=auto';

test('gate + ids: npVer 8 only; mode ids exactly as aspect.js, unknown -> fit', () => {
  assert.equal(aspNative(8), true);
  assert.equal(aspNative(7), false);
  for (const m of MODES) assert.equal(aspOf(m), m);
  assert.deepEqual(MODES, ['fit', 'fill', 'stretch', 'zoom', '169', '43']);
  assert.equal(aspOf('wide'), 'fit');
  assert.equal(aspOf(undefined), 'fit');
});

test('facade npVer 8: open.aspect, then cmd aspect {m} only on change, kept for a reopen', () => {
  const { v, ev, sent } = rig();
  v.open({ path: P, aspect: 'zoom' });
  assert.equal(sent[0].cmd, 'open');
  assert.equal(sent[0].aspect, 'zoom');
  ev({ ev: 'ready', dur: 60000 });
  v.aspect('zoom'); // same: nothing sent
  assert.equal(sent.length, 1);
  v.aspect('169');
  assert.deepEqual(sent[1], { cmd: 'aspect', m: '169' });
  v.aspect('nope');
  assert.deepEqual(sent[2], { cmd: 'aspect', m: 'fit' });
  assert.equal(v.error, null);
});

test('facade old app (no open.aspect): open unchanged, aspect() sends nothing (no unknown_cmd error)', () => {
  const sent = [];
  const app = { np: (j) => (sent.push(JSON.parse(j)), JSON.parse(j).cmd === 'open' ? '{"ok":true}' : '{"ok":false,"err":"unknown_cmd"}') };
  const win = {};
  const v = new NativeVideo(app, { now: () => 1000, wall: () => 1764700000000, doc: null, win });
  v.open({ path: P });
  assert.ok(!('aspect' in sent[0]));
  win.zappNP.ev(JSON.stringify({ id: v.id, ev: 'ready', dur: 60000 }));
  v.aspect('fill');
  assert.equal(sent.length, 1);
  assert.equal(v.error, null);
});

test('live open: aspect only when given', () => {
  const base = { cid: 3, v: 'p0', s: 'p01', lat: { sync: 12, max: 20 } };
  assert.ok(!('aspect' in liveOpen(base)));
  assert.equal(liveOpen({ ...base, aspect: '43' }).aspect, '43');
});

test('wiring: VOD + live open on npVer 8 only, Toolbox / key send the pick', () => {
  assert.match(src('./VodPlayer.svelte'), /const aspect = npm\.aspNative\(ver\) \? aspectOf\('vod'\) : undefined;/);
  assert.match(src('./VodPlayer.svelte'), /nv\?\.aspect\(m\);/);
  assert.match(src('./livenative.js'), /aspect: aspNative\((?:npVer\(\)|ver)\) \? aspectOf\(`ch:\$\{ch\.id\}`\) : undefined/);
  assert.match(src('./Toolbox.svelte'), /setAspect\(akey\(\), m, video\(\)\), fac\(\)\?\.aspect\?\.\(m\)/);
});
