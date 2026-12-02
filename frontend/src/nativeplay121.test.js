import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { NativeVideo, statsOf, engineWhy, npVer } from './nativeplay.js';
import { engText, infoRows, statText } from './toolbox.js';

// dev121 (F9 native default, APK 0.8.2 = npVer 3): stats event + toolbox row, web-only reasons said plainly
const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');
const EN = JSON.parse(src('./locales/en.json'));
const get = (k) => k.split('.').reduce((o, x) => o?.[x], EN);
const fill = (s, p) => String(s).replace(/\{(\w+)\}/g, (_, x) => p[x] ?? '');
const t = (k, p = {}) => fill(get(k) ?? k, p);
const tp = (k, n) => fill(get(k)?.[n === 1 ? 'one' : 'other'] ?? k, { count: n });

function rig() {
  const app = { np: () => '{"ok":true}', npVer: () => 3 };
  const win = {};
  const v = new NativeVideo(app, { now: () => 1000, wall: () => 1764700000000, doc: null, win });
  const ev = (o) => win.zappNP.ev(JSON.stringify({ id: v.id, ...o }));
  return { v, ev, win };
}

test('statsOf: clean numbers, bad -> 0 / -1, nothing usable -> null', () => {
  assert.deepEqual(statsOf({ n: 2, ms: 1250.4, ff: 812, cls: 'hi' }), { n: 2, ms: 1250, ff: 812, cls: 'hi' });
  assert.deepEqual(statsOf({ n: -1, ms: 'x', ff: -1, cls: 'zz' }), { n: 0, ms: 0, ff: -1, cls: '' });
  assert.equal(statsOf({}), null);
  assert.equal(statsOf(null), null);
});

test('stats event: kept on the facade, reset on open, older play ids dropped, fires no DOM event', () => {
  const { v, ev, win } = rig();
  v.open({ path: '/api/vod/movie/1/play?mode=auto', fmt: 'file' });
  let fired = 0;
  for (const x of ['timeupdate', 'waiting', 'playing', 'tracks']) v.addEventListener(x, () => fired++);
  ev({ ev: 'stats', n: 0, ms: 0, ff: 640, cls: 'hi' });
  assert.deepEqual(v.stats, { n: 0, ms: 0, ff: 640, cls: 'hi' });
  ev({ ev: 'stats', n: 1, ms: 300, ff: 640, cls: 'hi' });
  assert.equal(v.stats.n, 1);
  assert.equal(fired, 0);
  const old = v.id;
  v.open({ path: '/api/vod/movie/2/play?mode=auto', fmt: 'file' });
  assert.equal(v.stats, null);
  win.zappNP.ev(JSON.stringify({ ev: 'stats', id: old, n: 9, ms: 9, ff: 9, cls: 'lo' }));
  assert.equal(v.stats, null);
});

test('statText + infoRows: "Playback" row after TV audio, plural, buffer class', () => {
  assert.equal(statText(null, t, tp), '');
  assert.equal(statText({ n: 1, ms: 1250, ff: 812, cls: 'hi' }, t, tp), '1 stall · 1.3 s stalled · first frame 812 ms · 60 s buffer');
  assert.equal(statText({ n: 0, ms: 0, ff: -1, cls: '' }, t, tp), '0 stalls · 0.0 s stalled');
  assert.equal(statText({ n: 3, ms: 4000, ff: 900, cls: 'lo' }, t, tp), '3 stalls · 4.0 s stalled · first frame 900 ms · 30 s buffer');
  const rows = infoRows({ eng: 'Native player', np: { fps: 24, audio: 'passthrough' }, st: 'x' });
  assert.deepEqual(rows.map((r) => r[0]), ['eng', 'npv', 'npa', 'st']);
  assert.equal(t('tools.row.st'), 'Playback');
  assert.deepEqual(infoRows({}), []);
});

test('night / A/V reasons say the web player is used (not a mystery)', () => {
  assert.equal(engText({ n: false, why: 'night' }, t), 'Web player · night mode uses the web player for now');
  assert.equal(engText({ n: false, why: 'av' }, t), 'Web player · A/V delay uses the web player for now');
  assert.match(t('tools.nightWeb'), /web player/);
  assert.match(t('tools.avWeb'), /web player/);
  const info = { native: { ok: true, mode: 'direct' } };
  assert.equal(engineWhy({ info, night: 'soft', ver: 3 }), 'night');
  assert.equal(engineWhy({ info, av: 100, ver: 3 }), 'av');
  assert.equal(engineWhy({ info, sub: 1, ver: 3 }), '');
});

test('npVer 3 (APK 0.8.2) passes every npVer >= 2 gate', () => {
  assert.equal(npVer({ npVer: () => 3 }), 3);
});

test('Toolbox wires the stats row and the native hints', () => {
  const s = src('./Toolbox.svelte');
  assert.match(s, /st: statText\(f\?\.stats, t, tp\)/);
  assert.match(s, /\{#if nat\}<p class="hint">\{t\('tools\.nightWeb'\)\}/);
  assert.match(s, /\{#if nat\}<p class="hint">\{t\('tools\.avWeb'\)\}/);
});
