import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { npLive, natOk } from './livegate.js';
import { liveOpen, natWin, errAct, reopen, PAUSE_MS, TRIES } from './livenp.js';
import { NativeVideo } from './nativeplay.js';

// dev125 (F9 S9, APK 0.9.0 = npVer 7): native live full screen, pure parts + facade live fields
const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');
const app = (ver = 7, on = true) => ({ np: () => '{"ok":true}', npEnabled: () => on, npVer: () => ver });
const tiles = (...ids) => [0, 1, 2, 3].map((k) => ({ ch: ids[k] != null ? { id: ids[k] } : null }));
const G = (o = {}) => ({ tv: true, full: true, i: 0, active: 0, tiles: tiles(5), cc: false, web: false, app: app(), ...o });

test('gate: TV + full screen + only this tile + captions off + not web-only + npEnabled + npVer 7', () => {
  assert.equal(natOk(G()), true);
  assert.equal(natOk(G({ tv: false })), false);
  assert.equal(natOk(G({ full: false })), false);
  assert.equal(natOk(G({ i: 1 })), false); // not the sound tile
  assert.equal(natOk(G({ tiles: tiles(5, 6) })), false); // multiview
  assert.equal(natOk(G({ tiles: tiles(null, 6), i: 0 })), false);
  assert.equal(natOk(G({ i: 1, active: 1, tiles: tiles(null, 6) })), true); // the only channel, in tile 2
  assert.equal(natOk(G({ cc: true })), false); // captions need hls.js
  assert.equal(natOk(G({ web: true })), false); // native failed on this channel this session
  assert.equal(natOk(G({ app: app(6) })), false); // APK 0.8.5: live stays hls.js
  assert.equal(natOk(G({ app: app(7, false) })), false); // Native setting off / auto-off
  assert.equal(natOk(G({ app: undefined })), false);
  assert.equal(natOk(G({ app: { npEnabled: () => true, npVer: () => 7 } })), false); // no np bridge
});

test('gate: web stops at the first compare (tv false never reads the app)', () => {
  let read = 0;
  const a = { get np() { read++; return () => ''; }, npEnabled: () => (read++, true), npVer: () => (read++, 7) };
  assert.equal(natOk(G({ tv: false, app: a })), false);
  assert.equal(read, 0);
  assert.equal(npLive({ np: () => '', npEnabled: () => { throw new Error('x'); } }), false);
  assert.equal(npLive({ np: () => '', npEnabled: () => 'true', npVer: () => 7 }), false); // strict true
  assert.equal(npLive({ np: () => '', npEnabled: () => true }), false); // no npVer = 1
});

test('gate: player.svelte.js asks it behind `TV &&`, livenative.js only by dynamic import', () => {
  const p = src('./player.svelte.js');
  assert.match(p, /if \(TV && natOk\(/);
  assert.ok(!/import .* from '\.\/livenative\.js'/.test(p));
  assert.match(p, /import\('\.\/livenative\.js'\)/);
});

test('open: path with v= + s= + liveQuery, kind live, fmt hls, latency / latencyMax from the preset, fx, fps null', () => {
  const o = liveOpen({ cid: 12, v: 'abc0', s: 'abc01', q: '&a=1', lat: { sync: 12, max: 20 }, night: 'balanced', av: 120, ao: true, title: 'News' });
  assert.deepEqual(o, {
    path: '/api/live/12/index.m3u8?v=abc0&s=abc01&a=1', kind: 'live', fmt: 'hls', live: true, latency: 12000, latencyMax: 20000,
    title: 'News', fx: { night: 'balanced', av: 120 }, fps: null, vOff: true,
  });
  assert.equal(liveOpen({ cid: 1, v: 'x', s: 'y', lat: { sync: 8, max: 14 } }).latency, 8000);
  assert.equal(liveOpen({ cid: 1, v: 'x', s: 'y', lat: { sync: 18, max: 30 } }).latencyMax, 30000);
});

test('facade: live open fields, pos.edge, goLive = {cmd:"live"}, seek = window ms; VOD open unchanged', () => {
  const sent = [];
  const a = { np: (j) => (sent.push(JSON.parse(j)), '{"ok":true}') };
  const win = {};
  let now = 1000;
  const v = new NativeVideo(a, { now: () => now, wall: () => 1764700000000, doc: null, win });
  const ev = (o) => win.zappNP.ev(JSON.stringify({ id: v.id, ...o }));
  v.open(liveOpen({ cid: 3, v: 'p0', s: 'p01', lat: { sync: 12, max: 20 }, title: 'C' }));
  const o = sent[0];
  assert.equal(o.cmd, 'open');
  assert.equal(o.path, '/api/live/3/index.m3u8?v=p0&s=p01');
  assert.deepEqual([o.kind, o.fmt, o.live, o.latency, o.latencyMax, o.fps, o.night, o.avdelay, o.rep, o.audio, o.text], ['live', 'hls', true, 12000, 20000, null, 'off', 0, null, null, null]);
  assert.equal(v.edge, -1);
  ev({ ev: 'ready', dur: -1, live: true });
  ev({ ev: 'playing' });
  ev({ ev: 'pos', pos: 108000, dur: -1, seekStart: 0, seekEnd: 120000, rate: 1, at: 1764700000000, buf: 118000, edge: 108000 });
  assert.equal(v.edge, 108);
  assert.ok(Number.isNaN(v.duration));
  assert.equal(v.seekable.end(0), 120);
  v.currentTime = 60;
  assert.deepEqual(sent.at(-1), { cmd: 'seek', ms: 60000 });
  assert.equal(v.currentTime, 60);
  v.goLive();
  assert.deepEqual(sent.at(-1), { cmd: 'live' });
  assert.equal(v.currentTime, 108); // local clock jumps to the live point at once
  // VOD: no latencyMax, live false
  v.open({ path: '/api/vod/movies/1/play', fmt: 'file' });
  assert.ok(!('latencyMax' in sent.at(-1)));
  assert.equal(sent.at(-1).live, false);
  assert.equal(sent.at(-1).latency, null);
});

test('window: [seekStart, seekEnd], live point = edge (clamped; unknown = end), dvr = 2 s behind it', () => {
  assert.equal(natWin(0, 0, -1, 0), null); // no window yet
  assert.deepEqual(natWin(0, 120, 108, 108.4), { start: 0, live: 108, cur: 108.4, dvr: false });
  assert.deepEqual(natWin(0, 120, 108, 106.5), { start: 0, live: 108, cur: 106.5, dvr: false });
  assert.equal(natWin(0, 120, 108, 105.9).dvr, true);
  assert.equal(natWin(0, 120, -1, 100).live, 120);
  assert.equal(natWin(0, 120, 150, 100).live, 120);
  assert.equal(natWin(10, 120, 5, 100).live, 10);
});

const B = (o) => JSON.stringify(o);
test('errors: 502 / 503 server reasons stop like hls.js (busy / limit / cooldown / recording), others retry', () => {
  for (const reason of ['busy', 'limit', 'cooldown', 'recording']) {
    const a = errAct({ code: 'http', http: 503, body: B({ reason, max: 2 }), first: true });
    assert.equal(a.act, 'stop', reason);
    assert.equal(a.why.reason, reason);
  }
  assert.deepEqual(errAct({ code: 'http', http: 502, body: B({ reason: 'no data' }), first: true }), { act: 'retry', why: { reason: 'no data' } });
  assert.equal(errAct({ code: 'http', http: 502, body: B({ reason: 'no data' }) }, { tries: TRIES }).act, 'stop');
  assert.deepEqual(errAct({ code: 'http', http: 404, body: 'x', first: true }), { act: 'retry', why: null }); // http: never an engine failure
  assert.equal(errAct({ code: 'http', http: 503, body: 'not json' }).act, 'retry');
});

test('errors: engine failure -> web; network / source / behind_live -> retry ladder; 2nd engine error -> web', () => {
  assert.deepEqual(errAct({ code: 'decoder', first: true }), { act: 'web', why: 'err' });
  assert.deepEqual(errAct({ code: 'network', first: true }), { act: 'web', why: 'err' }); // before any native frame
  assert.deepEqual(errAct({ code: 'disabled' }), { act: 'web', why: 'off' });
  assert.deepEqual(errAct({ code: 'origin' }), { act: 'web', why: 'err' });
  assert.deepEqual(errAct({ code: 'parse', off: true }), { act: 'web', why: 'off' });
  for (const code of ['network', 'source', 'behind_live']) {
    assert.equal(errAct({ code, first: false }, { tries: 0 }).act, 'retry', code);
    assert.equal(errAct({ code, first: false }, { tries: TRIES - 1 }).act, 'retry', code);
    assert.equal(errAct({ code, first: false }, { tries: TRIES }).act, 'stop', code);
  }
  assert.deepEqual(errAct({ code: 'decoder', first: false }, { eng: 0 }), { act: 'retry', why: null, eng: true });
  assert.deepEqual(errAct({ code: 'decoder', first: false }, { eng: 1 }), { act: 'web', why: 'err' });
  assert.equal(errAct({ code: 'audio', first: false }, { eng: 0, tries: TRIES }).act, 'stop');
  assert.deepEqual(errAct(null), { act: 'retry', why: null, eng: true }); // unknown after a frame: engine error, one reopen
});

test('reopen: play after > 15 s paused or after the app stopped by itself = fresh open', () => {
  assert.equal(reopen(false, 1000, 1000 + PAUSE_MS), false);
  assert.equal(reopen(false, 1000, 1001 + PAUSE_MS), true);
  assert.equal(reopen(true, 1000, 2000), true);
  assert.equal(reopen(false, 0, 1e9), false); // never paused
});

test('toolbox reaches the live facade (np prop) and the web handover', () => {
  const tb = src('./Toolbox.svelte');
  assert.match(tb, /np = \(\) => null/);
  assert.match(tb, /toWeb\('fx'\)/);
  assert.match(src('./TvBar.svelte'), /np=\{activeNp\}/);
});
