import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { NativeVideo, clockAt, useNative, npCap, capOf, fmtOf } from './nativeplay.js';

const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');
const CAP = 'v:h264,hevc,hevc10;a:aac,ac3,eac3;p:ac3,eac3;h:hdr10;c:mkv,mp4,ts';

// dev119: native Media3 engine, web side
function fakeApp(caps = { v: 1, cap: CAP }, answer = () => '{"ok":true}') {
  const sent = [];
  return { sent, np: (j) => (sent.push(JSON.parse(j)), answer(JSON.parse(j))), caps: () => JSON.stringify(caps), cmds: () => sent.map((c) => c.cmd) };
}
function fakeDoc() {
  const cls = new Set();
  const head = { kids: [], appendChild: (x) => head.kids.push(x) };
  return { cls, head, createElement: () => ({}), documentElement: { classList: { add: (c) => cls.add(c), remove: (c) => cls.delete(c) } } };
}
function rig(app = fakeApp()) {
  let now = 1000;
  let wall = 1764700000000;
  const win = {};
  const doc = fakeDoc();
  const v = new NativeVideo(app, { now: () => now, wall: () => wall, doc, win });
  const evs = [];
  for (const t of ['play', 'pause', 'playing', 'waiting', 'seeking', 'seeked', 'timeupdate', 'durationchange', 'loadedmetadata', 'ended', 'error'])
    v.addEventListener(t, () => evs.push(t));
  // the app's events: a JSON string, id = the current play session unless given
  const ev = (o) => win.zappNP.ev(JSON.stringify({ id: v.id, ...o }));
  return { v, app, win, doc, evs, ev, tick: (ms) => ((now += ms), (wall += ms)), wall: () => wall };
}

test('engine choice: native only on an ok server plan, full screen, nothing the engine lacks yet', () => {
  const info = { native: { ok: true, mode: 'direct' } };
  assert.equal(useNative({ info }), true);
  assert.equal(useNative({ info: { native: { ok: false, mode: 'transcode' } } }), false);
  assert.equal(useNative({ info: {} }), false); // old server: no native block
  assert.equal(useNative({ info: null }), false);
  assert.equal(useNative({ info, full: false }), false);
  assert.equal(useNative({ info, sub: 0 }), false); // subtitles: npVer 2+
  assert.equal(useNative({ info, night: 'night' }), false); // night preset: web engine (before npVer 4)
  assert.equal(useNative({ info, night: 'off', av: 100 }), false); // A/V delay
  assert.equal(useNative({ info, ao: true }), false); // audio only: npVer 2+
  assert.equal(useNative({ info, night: 'off', av: 0, sub: -1 }), true);
  assert.deepEqual(['direct', 'remux', 'transcode'].map(fmtOf), ['file', 'hls', 'hls']);
});

test('cap: only the cap field of ZappApp.caps(), contract chars only', () => {
  assert.equal(capOf(fakeApp()), CAP);
  assert.equal(npCap(fakeApp()), CAP);
  assert.equal(capOf(fakeApp({ v: 1, cap: 'V:H264' })), '');
  assert.equal(capOf(fakeApp({ v: 1, cap: 'v:' + 'h264,'.repeat(200) })), '');
  assert.equal(capOf(fakeApp({ v: 1, cap: 'v:;a:;p:;h:;c:' })), 'v:;a:;p:;h:;c:'); // the app's fallback: server plans transcode, ok false
  assert.equal(capOf({ caps: () => 'not json' }), '');
  assert.equal(capOf({}), '');
  assert.equal(npCap(undefined), '');
  assert.equal(npCap({ caps: fakeApp().caps }), ''); // old APK: no np
});

test('clock: pos + (now - at) * rate, frozen when not running, capped at the duration', () => {
  assert.equal(clockAt(null, 5), 0);
  assert.equal(clockAt({ pos: 10000, at: 0, rate: 1, run: false, dur: 0 }, 5000), 10);
  assert.equal(clockAt({ pos: 10000, at: 0, rate: 1, run: true, dur: 0 }, 2500), 12.5);
  assert.equal(clockAt({ pos: 10000, at: 0, rate: 2, run: true, dur: 0 }, 1000), 12);
  assert.equal(clockAt({ pos: 10000, at: 1000, rate: 1, run: true, dur: 0 }, 500), 10); // clock never runs back
  assert.equal(clockAt({ pos: 9000, at: 0, rate: 1, run: true, dur: 10000 }, 5000), 10);
});

test('facade: open sends a path only with fmt + id, page goes transparent, stop restores it', () => {
  const { v, app, doc } = rig();
  for (const bad of ['https://evil.example/api/x', '//evil.example/api/x', '/other/x', '/api/a b', '/api/x#y'])
    assert.throws(() => v.open({ path: bad }), bad);
  assert.equal(app.sent.length, 0);
  assert.equal(v.open({ path: '/api/vod/movies/5/play?mode=auto&v=ab&cap=x', kind: 'movie', fmt: 'file', startMs: 61234.4, title: 'T' }), true);
  assert.deepEqual(app.sent[0], {
    cmd: 'open', path: '/api/vod/movies/5/play?mode=auto&v=ab&cap=x', kind: 'movie', fmt: 'file', startMs: 61234,
    live: false, latency: null, audio: null, text: null, title: 'T', id: v.id, rep: null, // dev120: rep
  });
  assert.ok(v.id > 0);
  assert.ok(doc.cls.has('np'));
  assert.ok(doc.head.kids.length <= 1); // the html.np style once per page
  assert.equal(v.currentTime, 61.234);
  assert.ok(Number.isNaN(v.duration));
  v.stop();
  assert.deepEqual(app.cmds(), ['open', 'stop']);
  assert.ok(!doc.cls.has('np'));
  v.stop(); // idempotent: no second stop
  assert.deepEqual(app.cmds(), ['open', 'stop']);
});

test('facade: events map to <video> events, the clock interpolates between 500 ms position messages', () => {
  const { v, app, evs, tick, ev, wall } = rig();
  v.open({ path: '/api/p', startMs: 0 });
  v.play();
  assert.deepEqual(app.cmds(), ['open', 'play']);
  assert.equal(v.paused, false);
  ev({ ev: 'ready', dur: 7200000, live: false });
  ev({ ev: 'playing' });
  ev({ ev: 'pos', pos: 0, dur: 7200000, seekStart: 0, seekEnd: 7200000, rate: 1, at: wall() });
  assert.equal(v.started, true);
  assert.deepEqual(evs, ['play', 'durationchange', 'loadedmetadata', 'playing', 'timeupdate']);
  assert.equal(v.duration, 7200);
  tick(250);
  assert.equal(v.currentTime, 0.25);
  tick(250);
  ev({ ev: 'pos', pos: 480, dur: 7200000, seekStart: 0, seekEnd: 7200000, rate: 1, at: wall() - 40 }); // read 40 ms ago
  assert.equal(v.currentTime, 0.52); // re-anchored on the app's position + its read time (no drift)
  ev({ ev: 'pos', pos: 520, dur: -1, rate: 1, at: wall() + 99999 }); // skewed clock: anchored now; dur -1 = unknown, kept
  assert.equal(v.currentTime, 0.52);
  assert.equal(v.duration, 7200);
  tick(100);
  assert.equal(v.currentTime, 0.62);
  assert.equal(v.seekable.length, 1);
  assert.equal(v.seekable.end(0), 7200);
  ev({ ev: 'waiting' });
  tick(1000);
  assert.equal(v.currentTime, 0.62); // buffering: the clock stands still
  ev({ ev: 'playing' });
  evs.length = 0;
  v.currentTime = 100.5;
  assert.equal(v.seeking, true);
  assert.deepEqual(app.sent.at(-1), { cmd: 'seek', ms: 100500 });
  ev({ ev: 'seeked' });
  ev({ ev: 'pos', pos: 100500, dur: 7200000, rate: 1, at: wall() });
  assert.equal(v.seeking, false);
  assert.deepEqual(evs, ['seeking', 'seeked', 'timeupdate']);
  v.pause();
  assert.equal(v.paused, true);
  assert.deepEqual(app.sent.at(-1), { cmd: 'pause' });
  const at = v.currentTime;
  tick(5000);
  assert.equal(v.currentTime, at);
  ev({ ev: 'paused' }); // the app's echo: no second pause event
  assert.equal(evs.filter((e) => e === 'pause').length, 1);
  ev({ ev: 'size', w: 3840, h: 2160, par: 1 });
  ev({ ev: 'mode', fps: 23.976, hdr: 'hdr10', audio: 'pass:eac3', vcodec: 'video/hevc', acodec: 'audio/eac3' });
  assert.deepEqual([v.videoWidth, v.videoHeight, v.mode.audio], [3840, 2160, 'pass:eac3']);
  v.play();
  ev({ ev: 'playing' });
  ev({ ev: 'pos', pos: 7200000, dur: 7200000, rate: 1, at: wall() });
  ev({ ev: 'ended' });
  assert.equal(v.ended, true);
  assert.equal(v.paused, true);
  assert.deepEqual(evs.slice(-2), ['pause', 'ended']); // <video> order: pause, then ended
  assert.equal(v.currentTime, 7200);
  v.play(); // at the end = the app restarts from 0
  assert.equal(v.currentTime, 0);
  assert.equal(app.cmds().at(-1), 'play');
});

test('facade: app error carries code + http + body + first/off; refusals and a broken bridge are errors too', () => {
  const { v, evs, ev } = rig();
  v.open({ path: '/api/p' });
  ev({ ev: 'error', code: 'decoder', first: true, off: false, name: 'ERROR_CODE_DECODER_INIT_FAILED' });
  assert.deepEqual([v.error.code, v.error.http, v.error.first, v.error.name], ['decoder', 0, true, 'ERROR_CODE_DECODER_INIT_FAILED']);
  ev({ ev: 'error', code: 'http', http: 503, body: '{"reason":"busy"}', first: true, off: false });
  assert.deepEqual([v.error.code, v.error.http, v.error.body], ['http', 503, '{"reason":"busy"}']);
  assert.equal(evs.filter((e) => e === 'error').length, 2);
  ev('{not json'); // ignored
  ev({ ev: 'playing', id: v.id - 1 }); // an older play session: dropped
  assert.ok(!evs.includes('playing'));
  const ref = rig(fakeApp(undefined, (c) => (c.cmd === 'open' ? '{"ok":false,"err":"disabled"}' : '{"ok":true}')));
  assert.equal(ref.v.open({ path: '/api/p' }), false);
  assert.deepEqual([ref.v.error.code, ref.v.error.first], ['disabled', true]);
  assert.deepEqual(ref.evs, ['error']);
  const bad = rig({ np: () => { throw new Error('gone'); }, caps: () => '{}' });
  assert.equal(bad.v.open({ path: '/api/p' }), false);
  assert.equal(bad.v.error.code, 'bridge');
});

test('facade: the app stopped by itself (Home): paused, play() reopens at the spot; setting -> Web = disabled error', () => {
  const { v, app, evs, ev, tick, wall, doc } = rig();
  v.open({ path: '/api/p', fmt: 'file', startMs: 0 });
  v.play();
  ev({ ev: 'playing' });
  ev({ ev: 'pos', pos: 60000, dur: 7200000, rate: 1, at: wall() });
  tick(500);
  ev({ ev: 'stopped', why: 'app' });
  assert.equal(v.paused, true);
  assert.equal(evs.at(-1), 'pause');
  assert.ok(!doc.cls.has('np'));
  const id0 = v.id;
  v.play();
  const o = app.sent.at(-1);
  assert.deepEqual([o.cmd, o.startMs, o.fmt, o.path], ['open', 60500, 'file', '/api/p']);
  assert.ok(v.id > id0 && o.id === v.id);
  assert.ok(doc.cls.has('np'));
  ev({ ev: 'stopped', why: 'off' });
  assert.equal(v.error.code, 'disabled');
});

test('facade: events of an old (stopped) player are ignored', () => {
  const a = rig();
  a.v.open({ path: '/api/p' });
  a.v.stop();
  a.evs.length = 0;
  a.ev({ ev: 'playing' });
  assert.deepEqual(a.evs, []);
});

test('VodPlayer: gate, cap on /info + /play, path only, fallback rules', () => {
  const s = src('./VodPlayer.svelte');
  // web: TV is false, nothing else runs, nativeplay.js never loads
  // dev120: same gate, split so the toolbox can say why web was used
  assert.match(s, /const npApp = \(\) => TV && !rec && typeof window\.ZappApp\?\.np === 'function';/);
  // 1.1.4-dev1: the server's TV config (engine web) comes before the app's own switch (reason 'srv')
  assert.match(s, /if \(npApp\(\) && !webOnly\) \{\n(\s*\/\/[^\n]*\n)?\s*const why = !full \? 'full' : m !== 'auto' \? 'mode' : srvWeb\(\) \? 'srv' : window\.ZappApp\.npEnabled\?\.\(\) !== true \? 'off' : '';/);
  assert.match(s, /else if \(!\(cap = \(npm \?\?= await import\('\.\/nativeplay\.js'\)\)\.npCap\(\)\)\) engSet\(false, 'cap'\);/);
  assert.match(s, /fetch\(`\$\{base\}\/info\?v=\$\{vid\}\$\{cap \? `&cap=\$\{encodeURIComponent\(cap\)\}` : ''\}`\)/);
  assert.match(s, /const path = `\$\{base\}\/play\?mode=\$\{ss \? 'remux' : 'auto'\}&v=\$\{vid\}\$\{tr\.q\(\)\}&cap=/);
  assert.match(s, /f\.open\(\{ path, kind, fmt: npm\.fmtOf\(use\), startMs:/);
  assert.doesNotMatch(s, /location\.origin|dt=|Bearer/); // no URL, no token to the app
  assert.match(s, /if \(h === 503\) return onBusy\(\);/);
  assert.match(s, /e\.code === 'disabled' \|\| e\.code === 'origin' \|\| \(h !== 502 && \(e\.first \|\| !startMs\)\)\) return toWeb\(true, /);
  assert.match(s, /video === nv \? toWeb\(true, 'err', 'start'\) : fail\('net'/); // start watchdog
  assert.match(s, /else if \(!full\) toWeb\(false, 'full'\)/); // dev144: only when not rectLive
  assert.match(s, /if \(toast\) showNote\(tt\('vod\.npWeb'\)\)/);
  assert.match(src('./locales/en.json'), /"npWeb": "Web player used"/);
  // web path unchanged: same element handlers, now named
  for (const h of ['onplay={onPlay}', 'onpause={onPause}', 'onplaying={onPlaying}', 'onwaiting={onWaiting}', 'ondurationchange={onDur}', 'onerror={onError}'])
    assert.ok(s.includes(h), h);
  // the main bundle never imports the chunk statically
  for (const f of ['./main.js', './App.svelte', './VodPlayer.svelte', './player.svelte.js']) assert.doesNotMatch(src(f), /import [^(]*from '\.\/nativeplay\.js'/, f);
});
