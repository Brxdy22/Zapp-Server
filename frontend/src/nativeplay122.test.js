import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { NativeVideo, engineWhy, fxNative } from './nativeplay.js';
import { engText } from './toolbox.js';

// dev122 (F9 S5/S10b, APK 0.8.3 = npVer 4, wiki "S5/S10b bridge contract"): night mode + A/V delay run in the app
const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');
const EN = JSON.parse(src('./locales/en.json'));
const get = (k) => k.split('.').reduce((o, x) => o?.[x], EN);
const t = (k, p = {}) => String(get(k) ?? k).replace(/\{(\w+)\}/g, (_, x) => p[x] ?? '');

function rig(ver = 4) {
  const sent = [];
  const app = { np: (j) => (sent.push(JSON.parse(j)), '{"ok":true}'), npVer: () => ver };
  const win = {};
  const v = new NativeVideo(app, { now: () => 1000, wall: () => 1764700000000, doc: null, win });
  const ev = (o) => win.zappNP.ev(JSON.stringify({ id: v.id, ...o }));
  return { v, ev, sent };
}
const info = { native: { ok: true, mode: 'direct' } };

test('engineWhy: npVer 4 keeps night / A/V on native; npVer <= 3 = dev121 rules', () => {
  assert.equal(engineWhy({ info, night: 'night', av: 200, ver: 4 }), '');
  assert.equal(engineWhy({ info, night: 'balanced', ver: 5 }), '');
  assert.equal(engineWhy({ info, night: 'subtle', ver: 3 }), 'night');
  assert.equal(engineWhy({ info, av: 50, ver: 3 }), 'av');
  assert.equal(engineWhy({ info, night: 'off', av: 0, ver: 3 }), '');
  assert.equal(engineWhy({ info, full: false, night: 'night', ver: 4 }), 'full');
  assert.equal(engineWhy({ info: { native: { ok: false } }, ver: 4 }), 'plan');
  assert.equal(fxNative(4), true);
  assert.equal(fxNative(3), false);
});

test('open carries night / avdelay (clean) only when given fx; old apps get the dev121 open', () => {
  const { v, sent } = rig();
  v.open({ path: '/api/vod/movies/1/play?mode=auto', fmt: 'file', fx: { night: 'night', av: 230 } });
  assert.equal(sent[0].cmd, 'open');
  assert.equal(sent[0].night, 'night');
  assert.equal(sent[0].avdelay, 250); // web steps of 50
  const o = rig(3);
  o.v.open({ path: '/api/vod/movies/1/play?mode=auto', fmt: 'file' });
  assert.ok(!('night' in o.sent[0]) && !('avdelay' in o.sent[0]));
  const b = rig();
  b.v.open({ path: '/api/vod/movies/1/play?mode=auto', fmt: 'file', fx: { night: 'bogus', av: 9999 } });
  assert.equal(b.sent[0].night, 'off');
  assert.equal(b.sent[0].avdelay, 500);
});

test('live night{preset} / avdelay{ms}: once per value, clamped; no fx at open = never sent', () => {
  const { v, sent } = rig();
  v.open({ path: '/api/vod/movies/1/play?mode=auto', fmt: 'file', fx: { night: 'off', av: 0 } });
  v.night('balanced');
  v.night('balanced');
  v.avDelay(120);
  v.avDelay(100);
  v.avDelay(-5);
  assert.deepEqual(sent.slice(1), [
    { cmd: 'night', preset: 'balanced' },
    { cmd: 'avdelay', ms: 100 },
    { cmd: 'avdelay', ms: 0 },
  ]);
  const o = rig(3);
  o.v.open({ path: '/api/vod/movies/1/play?mode=auto', fmt: 'file' });
  o.v.night('night');
  o.v.avDelay(100);
  assert.equal(o.sent.length, 1);
});

test('mode.fx read from the app (missing = "")', () => {
  const { v, ev } = rig();
  v.open({ path: '/api/vod/movies/1/play?mode=auto', fmt: 'file', fx: { night: 'night', av: 0 } });
  ev({ ev: 'mode', fps: 24, hdr: 'sdr', audio: 'pass:dts', vcodec: '', acodec: 'audio/vnd.dts', dec: '', adec: '', fx: 'na' });
  assert.equal(v.mode.fx, 'na');
  ev({ ev: 'mode', fps: 24, hdr: 'sdr', audio: 'pcm', vcodec: '', acodec: 'audio/ac3', dec: '', adec: 'c2.dolby' });
  assert.equal(v.mode.fx, '');
});

test('reasons: honest strings (too old, not available, recording)', () => {
  assert.equal(engText({ n: false, why: 'night' }, t), 'Web player · night mode (TV app too old)');
  assert.equal(engText({ n: false, why: 'av' }, t), 'Web player · A/V delay (TV app too old)');
  assert.equal(engText({ n: false, why: 'fx' }, t), 'Web player · night mode / A/V delay not available with this audio');
  assert.equal(engText({ n: false, why: 'rec' }, t), 'Web player · recording');
  assert.match(t('tools.fxNa'), /not available with this audio/);
  assert.equal(t('tools.fxWeb'), 'Use web player');
});

test('wiring: Toolbox sends live to the app on npVer 4, VodPlayer passes fx + npFx + rec reason', () => {
  const s = src('./Toolbox.svelte');
  assert.match(s, /const fxOn = \(\) => !vod \|\| !!vod\.npFx\?\.\(\)/); // dev125: VOD still asks npFx
  assert.match(s, /if \(fxOn\(\)\) f\.night\(p\);\s*else if \(p !== 'off'\) toWeb\('night'\);/);
  assert.match(s, /if \(fxOn\(\)\) f\.avDelay\(ms\);\s*else if \(ms > 0\) toWeb\('av'\);/);
  assert.match(s, /fxNa = f\?\.mode\?\.fx === 'na';/);
  assert.match(s, /onclick=\{\(\) => toWeb\('fx'\)\}>\{t\('tools\.fxWeb'\)\}/);
  const p = src('./VodPlayer.svelte');
  assert.match(p, /const fx = npm\.fxNative\(ver\) \? \{ night: nightPref\(\), av: avPref\(\) \} : null;/);
  assert.match(p, /npFx: \(\) => !!nv && npm\.fxNative\(npm\.npVer\(\)\)/);
  assert.match(p, /engSet\(false, 'rec'\)/);
});
