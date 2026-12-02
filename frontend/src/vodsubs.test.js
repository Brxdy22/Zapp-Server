// node --test frontend/src/vodsubs.test.js
// VOD subtitle choice on every device: track button always there, Toolbox subtitles row (D-pad), Off, delay.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { subChoices, label } from './tracks.js';
import { pick } from './tvnav-core.js';

const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');

test('subChoices: Off first, current marked, empty list still offers Off', () => {
  const subs = [{ lang: 'eng', title: 'SDH' }, { lang: 'ger', forced: true }];
  const off = subChoices(subs, -1);
  assert.deepEqual(off.map((c) => [c.id, c.on]), [[-1, true], [0, false], [1, false]]);
  assert.equal(off[0].off, true);
  assert.equal(off[1].track, subs[0]);
  assert.deepEqual(subChoices(subs, 1).map((c) => c.on), [false, false, true]);
  assert.deepEqual(subChoices([], -1).map((c) => [c.id, c.on]), [[-1, true]]);
  assert.deepEqual(subChoices(undefined, undefined).map((c) => c.id), [-1]);
  assert.equal(label(subs[0]), 'English · SDH');
});

test('VodPlayer: track button not gated on tracks, toolbox gets the track controller', () => {
  const s = src('./VodPlayer.svelte');
  assert.ok(!/tr\.has/.test(s), 'track menu must not hide when the source has no subtitles');
  assert.match(s, /\{#if info\}\{#await import\('\.\/TrackMenu\.svelte'\) then M\}<M\.default ctl=\{tctl\}/);
  assert.match(s, /vod=\{\{[^}]*ctl: tctl[ ,]/); // dev120: + np / eng / web after it
});

test('Toolbox: VOD subtitles row with Off + tracks, pressed = current, delay while one is on', () => {
  const s = src('./Toolbox.svelte');
  assert.match(s, /subs = subChoices\(d\?\.subs, d\?\.subCur\)/);
  assert.match(s, /\{#each subs as c \(c\.id\)\}\s*<button aria-pressed=\{c\.on\} onclick=\{\(\) => pickSub\(c\.id\)\}/);
  assert.match(s, /vod\.ctl\.pickSub\(id\)/);
  assert.match(s, /if \(id < 0\) return \(sub = null\)/); // Off hides the delay row
  assert.match(s, /\{#if sub\}\s*<section>\s*<b>\{t\('tools\.subDelay'\)\}/);
  // the row sits in the panel, so its buttons are plain D-pad targets (no tabindex=-1, no nav skip)
  const row = s.slice(s.indexOf("t('tracks.subs')"), s.indexOf("t('tools.subDelay')"));
  assert.ok(!/tabindex="-1"|data-nav-skip/.test(row));
});

test('D-pad reach: bar row tracks <-> tools, panel rows down to subtitles then delay', () => {
  const r = (l, t, w = 40, h = 30) => ({ left: l, top: t, right: l + w, bottom: t + h });
  // control bar: play, back, fwd, ... tracks, tools, mute
  const bar = [r(10, 600), r(60, 600), r(110, 600), r(500, 600), r(550, 600), r(600, 600)];
  assert.equal(pick(bar[4], bar, 'left'), 3); // tools -> tracks
  assert.equal(pick(bar[3], bar, 'right'), 4); // tracks -> tools
  // toolbox panel: speed row, subtitles row (Off, English, German), delay row
  const panel = [r(20, 100), r(70, 100), r(20, 150), r(70, 150), r(120, 150), r(20, 200), r(120, 200)];
  assert.equal(pick(panel[0], panel, 'down'), 2); // speed -> Off
  assert.equal(pick(panel[2], panel, 'right'), 3); // Off -> English
  assert.equal(pick(panel[4], panel, 'down'), 6); // German -> delay +
});
