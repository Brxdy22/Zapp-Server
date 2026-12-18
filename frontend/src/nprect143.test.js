import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { NativeVideo, boxOf } from './nativeplay.js';
import { natOk, engineStep, rectLive, NP_RECT, natBack, backStart } from './livegate.js';

// dev143: seamless Back out of native full screen (APK npVer 9 cmd rect: the picture moves into the dock / mini
// card box, nothing stops) + the TV mini card without controls (OK / click = full screen again).
const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');

const app = (ver, on = true) => ({ np: () => '{"ok":true}', npEnabled: () => on, npVer: () => ver });
const G = (o = {}) => ({ tv: true, full: true, i: 0, active: 0, tiles: [{ ch: { id: 1 } }, {}, {}, {}], cc: false, web: false, app: app(9), ...o });

test('NP_RECT = 9 (APK NpCore.VER 9); rectLive strict, broken bridge = false', () => {
  assert.equal(NP_RECT, 9);
  assert.equal(rectLive(app(9)), true);
  assert.equal(rectLive(app(10)), true);
  assert.equal(rectLive(app(8)), false);
  assert.equal(rectLive({}), false);
  assert.equal(rectLive(null), false);
  assert.equal(rectLive({ npVer: () => { throw new Error('x'); } }), false);
});

test('engine step by npVer: leaving full screen keeps native only on npVer 9 and only when native now', () => {
  const f = {};
  // full screen: native as before (any npVer 7+)
  assert.equal(engineStep(natOk(G({ app: app(8) })), null), 'native');
  // out of full screen, playing natively: npVer 9 stays (null = no engine change, the picture moves), 8 -> web
  assert.equal(engineStep(natOk(G({ full: false, keep: true })), f), null);
  assert.equal(engineStep(natOk(G({ full: false, keep: true, app: app(8) })), f), 'web');
  // out of full screen on hls.js: never a native start there (keep false)
  assert.equal(natOk(G({ full: false, keep: false })), false);
  assert.equal(engineStep(natOk(G({ full: false })), null), null);
  // multiview / captions / moved to web still leave native in the box too
  assert.equal(natOk(G({ full: false, keep: true, tiles: [{ ch: { id: 1 } }, { ch: { id: 2 } }, {}, {}] })), false);
  assert.equal(natOk(G({ full: false, keep: true, cc: true })), false);
  assert.equal(natOk(G({ full: false, keep: true, web: true })), false);
  assert.equal(natOk(G({ full: false, keep: true, app: app(9, false) })), false); // Native setting off
});

test('boxOf: rect px -> screen CSS px, outward rounding, viewport clamp, vw / vh always sent', () => {
  assert.deepEqual(boxOf({ left: 10.4, top: 20.6, width: 300.2, height: 168.9 }, 1, 960, 540), { x: 10, y: 20, w: 301, h: 170, vw: 960, vh: 540 });
  // old zoom model (rectScale 1.5): rects in style px -> screen px
  assert.deepEqual(boxOf({ left: 100, top: 10, width: 200, height: 112.5 }, 1.5, 1280, 720), { x: 150, y: 15, w: 300, h: 169, vw: 1280, vh: 720 });
  // clamp to the viewport
  assert.deepEqual(boxOf({ left: -5, top: 500, width: 100, height: 100 }, 1, 960, 540), { x: 0, y: 500, w: 95, h: 40, vw: 960, vh: 540 });
  for (const r of [null, { left: 0, top: 0, width: 0, height: 10 }, { left: 0, top: 0, width: 10, height: 0 }, { left: 2000, top: 0, width: 10, height: 10 }])
    assert.equal(boxOf(r, 1, 960, 540), null);
  assert.equal(boxOf({ left: 0, top: 0, width: 10, height: 10 }, 0, 960, 540), null);
});

function rig(ver = 9) {
  const sent = [];
  const a = { np: (j) => (sent.push(JSON.parse(j)), '{"ok":true}'), npVer: () => ver };
  const cls = new Set();
  const made = [];
  const de = { classList: { add: (c) => cls.add(c), remove: (c) => cls.delete(c) }, appendChild: (e) => ((e.isConnected = true), made.push(e)) };
  const doc = { head: { appendChild() {} }, createElement: () => ({ style: {} }), documentElement: de };
  const win = {};
  const v = new NativeVideo(a, { now: () => 0, wall: () => 0, doc, win });
  const ev = (o) => win.zappNP.ev(JSON.stringify({ id: v.id, ...o }));
  return { v, sent, cls, made, ev, cmds: () => sent.map((c) => c.cmd) };
}
const R = { left: 600, top: 340, width: 320, height: 180 };

test('facade view(): rect into the box (no stop / open), page shows with a hole; full again; sent once per change', () => {
  const { v, sent, cls, made, cmds } = rig();
  v.view(null); // full screen play (livenative.js start places before the open)
  v.open({ path: '/api/live/5/index.m3u8?v=a&s=b', kind: 'live', live: true });
  assert.deepEqual(cmds(), ['rect', 'open']); // the app keeps a rect across opens: full screen sent with it
  assert.deepEqual(sent[0], { cmd: 'rect', x: 0, y: 0, w: 0, h: 0 });
  assert.ok(cls.has('np') && !cls.has('npm'));
  // Back: the box (rectScale 1, viewport 960 x 540), no stop, no reopen
  assert.equal(v.view(R, 1, 960, 540, 9), true);
  assert.deepEqual(sent.at(-1), { cmd: 'rect', x: 600, y: 340, w: 320, h: 180, vw: 960, vh: 540 });
  assert.ok(!cmds().includes('stop'));
  assert.equal(cmds().filter((c) => c === 'open').length, 1);
  assert.ok(cls.has('npm') && !cls.has('np'));
  assert.equal(made.length, 1);
  assert.equal(made[0].className, 'nphole');
  assert.match(made[0].style.cssText, /left:600px;top:340px;width:320px;height:180px;border-radius:9px/);
  assert.deepEqual(v.box, { x: 600, y: 340, w: 320, h: 180, vw: 960, vh: 540 });
  // same box again (resize observer, layout): no bridge call
  const n = sent.length;
  v.view(R, 1, 960, 540, 9);
  assert.equal(sent.length, n);
  // zero-size box (not laid out): ignored, the last box stays
  assert.equal(v.view({ left: 0, top: 0, width: 0, height: 0 }, 1, 960, 540), false);
  assert.equal(sent.length, n);
  // a zap in the box: rect again first (the app clears it only on stop, sent anyway), then open
  v.open({ path: '/api/live/6/index.m3u8?v=a&s=c', kind: 'live', live: true });
  assert.deepEqual(cmds().slice(-2), ['rect', 'open']);
  assert.equal(sent.at(-2).w, 320);
  assert.ok(cls.has('npm'));
  // full screen again: full rect, page transparent again, still no stop
  v.view(null);
  assert.deepEqual(sent.at(-1), { cmd: 'rect', x: 0, y: 0, w: 0, h: 0 });
  assert.ok(cls.has('np') && !cls.has('npm'));
  assert.ok(!cmds().includes('stop'));
  v.stop();
  assert.ok(!cls.has('np') && !cls.has('npm'));
});

test('facade: an app-side stop clears the rect; play() reopens with the box again (stop, rect, open)', () => {
  const { v, cmds, cls, ev, sent } = rig();
  v.view(R, 1, 960, 540);
  v.open({ path: '/api/live/5/index.m3u8?v=a&s=b', kind: 'live', live: true });
  v.play();
  assert.deepEqual(cmds(), ['rect', 'open', 'play']);
  ev({ ev: 'playing' });
  ev({ ev: 'stopped', why: 'app' }); // Home / sleep: the app ended play and its rect
  assert.ok(!cls.has('npm'));
  v.play();
  assert.deepEqual(cmds().slice(-2), ['rect', 'open']);
  assert.equal(sent.at(-2).w, 320);
  assert.ok(cls.has('npm'));
});

test('facade without view() (VOD, older apps): no rect ever', () => {
  const { v, cmds } = rig(8);
  v.open({ path: '/api/vod/movies/5/play?mode=auto&v=ab', kind: 'movie' });
  v.play();
  v.stop();
  assert.ok(!cmds().includes('rect'));
});

test('older app fallback: a rewound native spot goes to hls.js as seconds behind live', () => {
  assert.equal(natBack(null, 1), null);
  assert.equal(natBack({ start: 0, live: 100, cur: 99, dvr: false }, 1), null); // at live: default start
  assert.equal(natBack({ start: 0, live: 100, cur: 99, dvr: true }, 1), null); // within BEHIND
  assert.deepEqual(natBack({ start: 0, live: 100, cur: 40, dvr: true }, 7), { id: 7, s: 60 });
  assert.equal(natBack({ start: 5, live: 5, cur: 0, dvr: true }, 1), null); // no window
  // hls.js first playlist: window [0, 120], live point 120 - 12 = 108; 60 s behind -> 48
  assert.equal(backStart({ fragmentStart: 0, edge: 120 }, 12, 60), 48);
  assert.equal(backStart({ fragmentStart: 0, edge: 120 }, 12, 500), 4); // before the window: EDGE_PAD in
  assert.equal(backStart({ fragmentStart: 0, edge: 120 }, 12, 0.5), null); // near live: default start
  assert.equal(backStart({ fragments: [{ start: 10 }], edge: 130 }, 12, 30), 88);
  assert.equal(backStart({}, 12, 30), null);
  assert.equal(backStart({ fragmentStart: 0, edge: 8 }, 12, 3), null); // window shorter than the live distance
});

test('wiring: natSync moves the picture (no restart), Player effect deps, mini card click / OK = full, web mini click', () => {
  const ps = src('./player.svelte.js');
  assert.match(ps, /keep: !!r\.nv \}\)\) return natIn\(i, ch, rebuild\)/);
  assert.match(ps, /if \(!step\) return r\.nv && NL\.place\(i\);/);
  assert.match(ps, /r\.back = natBack\(NL\.state\(r\.nv\), ch\.id\);[^]*?NL\.off\(i\);\s*T\[i\]\.load = true;/);
  assert.match(ps, /setDvr\(r, true\), h\.startLoad\(to\)/);
  const ln = src('./livenative.js');
  assert.match(ln, /place\(i\); \/\/ dev143[^\n]*\n\s*if \(f\.open\(o\)\) f\.play\(\);/);
  assert.match(ln, /f\.view\(r, rectScale\(\), innerWidth, innerHeight/);
  assert.match(ln, /new ResizeObserver\(later\)/);
  assert.match(ln, /if \(roOn === i\) unwatch\(\);\s*f\.stop\(\);/);
  const pl = src('./Player.svelte');
  assert.match(pl, /void \(P\.full, mvOn, docked, mini\), untrack\(natSync\)/);
  assert.match(pl, /if \(TV && !P\.full\) return toFull\(true\);/); // OK (tvok / Enter) on the card (dev144: dock too)
  assert.match(pl, /onclick=\{\(\) => act && miniFull\(\)\}/); // pointer click on the card
  assert.match(pl, /class="mcap" aria-hidden="true" onclick=\{miniFull\}/);
  assert.match(pl, /if \(TV && !P\.full && bar\) untrack\(hideBar\)/);
  assert.match(pl, /if \(!TV && !docked && i === P\.active && T\[i\]\.ch\) return fullscreen\(\);/);
  assert.match(pl, /html\.npm\) \.player\.tvmini::before \{\s*background: transparent;/);
  assert.match(pl, /\.player\.tvmini:hover::before/);
  assert.doesNotMatch(pl, /barup/);
});
