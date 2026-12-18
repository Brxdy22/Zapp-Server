import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { NativeVideo, afrNative, fpsOf } from './nativeplay.js';
import { afrText, infoRows } from './toolbox.js';

// dev123 (APK 0.8.4 = npVer 5): frame-rate match in the app (open.fps, mode.afr)
const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');
const EN = JSON.parse(src('./locales/en.json'));
const get = (k) => k.split('.').reduce((o, x) => o?.[x], EN);
const t = (k, p = {}) => String(get(k) ?? k).replace(/\{(\w+)\}/g, (_, x) => p[x] ?? '');

function rig(ver = 5) {
  const sent = [];
  const app = { np: (j) => (sent.push(JSON.parse(j)), '{"ok":true}'), npVer: () => ver };
  const win = {};
  const v = new NativeVideo(app, { now: () => 1000, wall: () => 1764700000000, doc: null, win });
  const ev = (o) => win.zappNP.ev(JSON.stringify({ id: v.id, ...o }));
  return { v, ev, sent };
}
const P = '/api/vod/movies/1/play?mode=auto';

test('afrNative / fpsOf', () => {
  assert.equal(afrNative(5), true);
  assert.equal(afrNative(4), false);
  assert.equal(fpsOf(23.976), 23.976);
  assert.equal(fpsOf(23.9760239), 23.976);
  assert.equal(fpsOf(25), 25);
  for (const x of [null, undefined, 0, 1, -24, 240, NaN, 'x', Infinity]) assert.equal(fpsOf(x), null, String(x));
});

test('open.fps only when the caller passes it (npVer 5); older apps get the dev122 open', () => {
  const { v, sent } = rig();
  v.open({ path: P, fmt: 'file', fps: 23.976 });
  assert.equal(sent[0].fps, 23.976);
  v.open({ path: P, fmt: 'file', fps: null });
  assert.equal(sent[1].fps, null);
  assert.ok('fps' in sent[1]);
  v.open({ path: P, fmt: 'file' });
  assert.equal('fps' in sent[2], false);
});

test('a reopen (after the app stopped) keeps fps', () => {
  const { v, ev, sent } = rig();
  v.open({ path: P, fmt: 'file', fps: 25 });
  ev({ ev: 'stopped', why: 'app' });
  v.play();
  const re = sent.filter((c) => c.cmd === 'open');
  assert.equal(re.length, 2);
  assert.equal(re[1].fps, 25);
});

test('mode.afr read from the app (missing / bad = "")', () => {
  const { v, ev } = rig();
  v.open({ path: P, fmt: 'file', fps: 23.976 });
  ev({ ev: 'mode', fps: 23.976, hdr: 'sdr', audio: 'pcm', vcodec: '', acodec: '', dec: '', adec: '', fx: '', afr: 'switched:23.976' });
  assert.equal(v.mode.afr, 'switched:23.976');
  ev({ ev: 'mode', fps: 24, hdr: 'sdr', audio: 'pcm', vcodec: '', acodec: '', dec: '', adec: '' });
  assert.equal(v.mode.afr, '');
  ev({ ev: 'mode', fps: 24, hdr: 'sdr', audio: 'pcm', vcodec: '', acodec: '', dec: '', adec: '', afr: 5 });
  assert.equal(v.mode.afr, '');
});

test('toolbox Frame rate line', () => {
  assert.equal(afrText({ fps: 23.976, afr: 'switched:23.976' }, t), '23.976 fps → 23.976 Hz');
  assert.equal(afrText({ fps: 23.976, afr: 'switched:47.952' }, t), '23.976 fps → 47.952 Hz');
  assert.equal(afrText({ fps: 30, afr: 'keep:60' }, t), '30 fps · TV already at 60 Hz');
  assert.equal(afrText({ fps: 23.976, afr: 'none' }, t), '23.976 fps · no matching TV mode');
  assert.equal(afrText({ fps: 24, afr: 'off' }, t), '24 fps · match off (TV app setting)');
  assert.equal(afrText({ fps: 24, afr: 'sys' }, t), '24 fps · match off (Android setting Never)');
  assert.equal(afrText({ fps: 23.976, afr: 'failed' }, t), '23.976 fps · TV did not switch');
  assert.equal(afrText({ fps: 0, afr: 'nofps' }, t), 'frame rate unknown');
  assert.equal(afrText({ fps: 0, afr: 'none' }, t), 'no matching TV mode');
  assert.equal(afrText({ fps: 24, afr: '' }, t), '');
  assert.equal(afrText(null, t), '');
  assert.equal(EN.tools.row.afr, 'Frame rate');
  // row after TV audio; none without an afr text (older apps: dev122 rows)
  const np = { fps: 24, hdr: 'sdr', audio: 'pcm' };
  assert.deepEqual(infoRows({ np, afr: '24 fps → 24 Hz' }).map((r) => r[0]), ['npv', 'npa', 'afr']);
  assert.deepEqual(infoRows({ np }).map((r) => r[0]), ['npv', 'npa']);
});

test('wiring: VodPlayer sends probe fps on npVer 5 only, Toolbox passes afrText', () => {
  const p = src('./VodPlayer.svelte');
  assert.match(p, /const fps = npm\.afrNative\(ver\) \? \(info\.native\.fps \?\? null\) : undefined;/);
  assert.match(p, /vOff: AO\.on && ver >= 2, fx, fps, sub(, aspect)?(, \.\.\.ptAfr\(npm\.cfgNative\(ver\)\))? \}\)/);
  assert.match(src('./Toolbox.svelte'), /afr: afrText\(f\?\.mode, t\),/);
});
