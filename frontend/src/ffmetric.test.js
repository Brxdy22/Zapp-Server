import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { bodyOf, ffSend, ffReset, secs, GAP, URL as MURL, FF_MAX } from './ffmetric.js';
import { tvDev } from './tvcfg.js';

// 1.2.1-dev1: first-frame metric (one POST per open, paired TV only, throttled, never blocks)
const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');
const now0 = 1e9;

test('bodyOf: only server fields, rounded, bad -> null', () => {
  assert.deepEqual(bodyOf({ eng: 'native', kind: 'live', ff: 812.4, cls: 'hi', zap: { keep: true, pl: 100, seg: 250.6, vinit: -1, ready: 700, ff: 9, x: 1 } }),
    { eng: 'native', kind: 'live', ff: 812, cls: 'hi', zap: { keep: true, pl: 100, seg: 251, vinit: -1, ready: 700 } });
  assert.deepEqual(bodyOf({ eng: 'web', kind: 'vod', ff: 0 }), { eng: 'web', kind: 'vod', ff: 0, cls: '' });
  assert.deepEqual(bodyOf({ eng: 'web', kind: 'vod', ff: 5, cls: 'x', zap: { pl: 'a', seg: -5 } }), { eng: 'web', kind: 'vod', ff: 5, cls: '' });
  for (const b of [undefined, {}, { eng: 'exo', kind: 'vod', ff: 1 }, { eng: 'web', kind: 'tv', ff: 1 }, { eng: 'web', kind: 'vod', ff: -1 },
    { eng: 'web', kind: 'vod', ff: FF_MAX + 1 }, { eng: 'web', kind: 'vod', ff: 'x' }, { eng: 'web', kind: 'vod', ff: NaN }])
    assert.equal(bodyOf(b), null, JSON.stringify(b));
  // a full body stays far under the server's 512 B cap
  const big = bodyOf({ eng: 'native', kind: 'live', ff: FF_MAX, cls: 'hi', zap: { keep: false, pl: FF_MAX, seg: FF_MAX, vinit: FF_MAX, ready: FF_MAX } });
  assert.ok(JSON.stringify(big).length < 200);
});

test('ffSend: paired TV only, one per GAP, on idle, fire-and-forget (errors swallowed)', () => {
  ffReset();
  const calls = [];
  const runs = [];
  const idle = (fn) => runs.push(fn);
  const f = (u, o) => (calls.push([u, o]), Promise.reject(new Error('down')));
  const m = { eng: 'web', kind: 'vod', ff: 1500 };
  assert.equal(ffSend(m, { device: false, f, now: now0, idle }), false);
  assert.equal(ffSend({ eng: 'web', kind: 'vod', ff: -3 }, { device: true, f, now: now0, idle }), false); // bad: no slot used
  assert.equal(ffSend(m, { device: true, f, now: now0, idle }), true);
  assert.equal(calls.length, 0); // nothing until idle
  runs.shift()();
  assert.equal(calls.length, 1);
  assert.equal(calls[0][0], MURL);
  assert.equal(calls[0][1].method, 'POST');
  assert.equal(calls[0][1].headers['content-type'], 'application/json');
  assert.deepEqual(JSON.parse(calls[0][1].body), { eng: 'web', kind: 'vod', ff: 1500, cls: '' });
  assert.equal(ffSend(m, { device: true, f, now: now0 + GAP - 1, idle }), false); // throttled
  assert.equal(ffSend(m, { device: true, f, now: now0 + GAP, idle }), true);
  const boom = () => {
    throw new Error('sync');
  };
  ffReset();
  assert.equal(ffSend(m, { device: true, f: boom, now: now0, idle }), true);
  assert.doesNotThrow(() => runs.at(-1)());
  ffReset();
  assert.equal(ffSend(m, { now: now0, f, idle }), tvDev.on); // default = tvcfg.js tvDev.on (false: not a TV)
});

test('secs: one decimal seconds', () => {
  assert.equal(secs(860), '0.9');
  assert.equal(secs(12345), '12.3');
  assert.equal(secs(null), '');
});

test('wiring: nativeplay stats once per open, web first frame VOD + live, Devices line, warm on TvHome', () => {
  const np = src('./nativeplay.js');
  assert.match(np, /if \(!this\.#ffm && this\.stats\?\.ff >= 0\) \{\n\s*this\.#ffm = true;\n\s*ffSend\(\{ eng: 'native'/);
  assert.match(np, /this\.#first = false;\n\s*this\.#ffm = false;/); // reset per open
  const vp = src('./VodPlayer.svelte');
  assert.match(vp, /if \(video !== nv\) ffSend\(\{ eng: 'web', kind: 'vod', ff: startMs \}\)/);
  const pl = src('./player.svelte.js');
  assert.match(pl, /if \(r\.ffT\) ffSend\(\{ eng: 'web', kind: 'live'/);
  assert.match(pl, /r\.ffT = rebuild \? 0 : performance\.now\(\)/);
  assert.match(pl, /prep\(i, ch, rebuild\);\n\s*r\.ffT = 0;/); // native start: the app's stats send it
  const dv = src('./Devices.svelte');
  assert.match(dv, /d\.ff\?\.length/);
  const en = JSON.parse(src('./locales/en.json'));
  for (const k of ['title', 'hint', 'part', 'live', 'vod', 'native', 'web']) assert.ok(en.devices.ff[k], k);
  assert.match(src('./TvHome.svelte'), /npWarm\(\)/);
});
