import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { NativeVideo, cfgNative, subNative } from './nativeplay.js';
import { liveOpen } from './livenp.js';
import { tvc, tvDev, ptAfr, npWarm, WARM_MS, startTvCfg, DEF } from './tvcfg.js';
import { ffReset } from './ffmetric.js';

// 1.2.1-dev1 (APK 1.5 = npVer 10): open.pt / open.afr from the server TV config, cmd warm, first-frame metric
const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');

function rig(ver = 10) {
  const sent = [];
  const app = { np: (j) => (sent.push(JSON.parse(j)), '{"ok":true}'), npVer: () => ver };
  const win = {};
  const v = new NativeVideo(app, { now: () => 1000, wall: () => 1764700000000, doc: null, win });
  const ev = (o) => win.zappNP.ev(JSON.stringify({ id: v.id, ...o }));
  return { v, ev, sent };
}
const opens = (sent) => sent.filter((c) => c.cmd === 'open');

test('cfgNative = npVer 10+; subNative unchanged (8+)', () => {
  assert.deepEqual([9, 10, 11].map(cfgNative), [false, true, true]);
  assert.deepEqual([7, 8, 10].map(subNative), [false, true, true]);
});

test('open: pt / afr only when given and valid (old APK: open unchanged)', () => {
  const { v, sent } = rig();
  v.open({ path: '/api/vod/movies/1/play?mode=auto', fmt: 'file' });
  assert.ok(!('pt' in opens(sent)[0]) && !('afr' in opens(sent)[0]));
  v.open({ path: '/api/vod/movies/1/play?mode=auto', fmt: 'file', pt: 'off', afr: 'all' });
  assert.equal(opens(sent)[1].pt, 'off');
  assert.equal(opens(sent)[1].afr, 'all');
  v.open({ path: '/api/vod/movies/1/play?mode=auto', fmt: 'file', pt: 'yes', afr: 'sometimes' });
  assert.ok(!('pt' in opens(sent)[2]) && !('afr' in opens(sent)[2]));
});

test('ptAfr: only for cfgNative apps and only once a real config is known', () => {
  assert.deepEqual(ptAfr(false, { ...DEF }, true), {});
  assert.deepEqual(ptAfr(true, { ...DEF }, false), {}); // built-in default: the app's own settings rule
  assert.deepEqual(ptAfr(true, { ...DEF, passthrough: 'off', afr: 'off' }, true), { pt: 'off', afr: 'off' });
  const o = liveOpen({ cid: 5, v: 'a', s: 'b', lat: { sync: 3, max: 9 }, ...ptAfr(true, { ...DEF }, true) });
  assert.equal(o.pt, 'auto');
  assert.equal(o.afr, 'vod');
  const old = liveOpen({ cid: 5, v: 'a', s: 'b', lat: { sync: 3, max: 9 }, ...ptAfr(false) });
  assert.ok(!('pt' in old) && !('afr' in old));
  // callers wire it through cfgNative
  assert.match(src('./VodPlayer.svelte'), /\.\.\.ptAfr\(npm\.cfgNative\(ver\)\)/);
  assert.match(src('./livenative.js'), /\.\.\.ptAfr\(cfgNative\(ver\)\)/);
});

test('startTvCfg: tvDev.on for a paired TV, src from the stored copy or the fresh answer', async () => {
  const store = {};
  globalThis.localStorage = { getItem: (k) => store[k] ?? null, setItem: (k, v) => (store[k] = v) };
  globalThis.requestIdleCallback = (fn) => fn();
  tvDev.on = tvDev.src = false;
  startTvCfg(false, () => Promise.resolve(null));
  assert.equal(tvDev.on, false);
  startTvCfg(true, () => Promise.resolve({ ok: false }));
  await new Promise((r) => setTimeout(r, 0));
  assert.deepEqual([tvDev.on, tvDev.src], [true, false]); // server down, nothing stored: DEF, no pt / afr sent
  startTvCfg(true, () => Promise.resolve({ ok: true, json: () => Promise.resolve({ tv_config: { passthrough: 'off' } }) }));
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(tvDev.src, true);
  assert.equal(tvc.passthrough, 'off');
});

test('npWarm: npVer 10+, Native on, server engine not web, paired TV, once per WARM_MS, never throws', () => {
  const sent = [];
  const app = (ver, on = true) => ({ np: (j) => sent.push(JSON.parse(j)), npVer: () => ver, npEnabled: () => on });
  tvDev.on = false;
  assert.equal(npWarm(app(10), 1e9), false);
  tvDev.on = true;
  assert.equal(npWarm(app(9), 1e9), false); // old APK: no unknown command
  assert.equal(npWarm(app(10, false), 1e9), false);
  assert.equal(npWarm(app(10), 1e9, { ...DEF, engine: 'web' }), false);
  assert.equal(npWarm(undefined, 1e9), false);
  assert.equal(sent.length, 0);
  assert.equal(npWarm(app(10), 1e9, { ...DEF }), true);
  assert.deepEqual(sent, [{ cmd: 'warm' }]);
  assert.equal(npWarm(app(10), 1e9 + WARM_MS - 1, { ...DEF }), false);
  assert.equal(npWarm({ np: () => { throw new Error('x'); }, npVer: () => 10, npEnabled: () => true }, 1e9 + WARM_MS, { ...DEF }), false);
});

test('native stats: one metric per open on the first ff >= 0 (live / vod, zap passed on)', async () => {
  const posts = [];
  globalThis.fetch = (u, o) => (posts.push([u, JSON.parse(o.body)]), Promise.resolve({ ok: true }));
  globalThis.requestIdleCallback = (fn) => fn();
  tvDev.on = true;
  ffReset();
  const { v, ev } = rig();
  v.open({ path: '/api/live/5/index.m3u8?v=a&s=b', fmt: 'hls', live: true });
  ev({ ev: 'stats', n: 0, ms: 0, ff: -1, cls: 'hi' }); // no frame yet
  ev({ ev: 'stats', n: 0, ms: 0, ff: 640, cls: 'hi', zap: { keep: true, pl: 90, seg: 200, vinit: -1, ready: 600 } });
  ev({ ev: 'stats', n: 1, ms: 300, ff: 640, cls: 'hi' }); // later stats of the same open: nothing
  assert.deepEqual(posts, [['/api/device/metric', { eng: 'native', kind: 'live', ff: 640, cls: 'hi', zap: { keep: true, pl: 90, seg: 200, vinit: -1, ready: 600 } }]]);
  ffReset();
  v.open({ path: '/api/vod/movies/2/play?mode=auto', fmt: 'file' });
  ev({ ev: 'stats', n: 0, ms: 0, ff: 1200, cls: 'lo' });
  assert.deepEqual(posts[1], ['/api/device/metric', { eng: 'native', kind: 'vod', ff: 1200, cls: 'lo' }]);
  tvDev.on = false;
  ffReset();
  v.open({ path: '/api/vod/movies/3/play?mode=auto', fmt: 'file' });
  ev({ ev: 'stats', n: 0, ms: 0, ff: 900, cls: 'lo' });
  assert.equal(posts.length, 2); // not a paired TV: nothing
});
