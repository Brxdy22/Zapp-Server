// node --test frontend/src/backstop56.test.js (dev56: Back twice = stop on TV, VOD mini = live mini, no TV volume)
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { backAct, armAfter, isBackKey, STOP_MS, dblBack } from './tvnav-core.js';
import { startLevel, keepsLevel } from './tvvol.js';

const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');

test('backAct precedence: native fullscreen > stop > first entry > step', () => {
  // native fullscreen wins over everything
  assert.equal(backAct({ fs: true, plain: true, playing: true, since: 500, dbl: true }), 'native');
  // hint up, plain, plays -> stop
  assert.equal(backAct({ plain: true, playing: true, since: 500 }), 'stop');
  // a double tap while playing is the stop, never the first entry jump
  assert.equal(backAct({ plain: true, playing: true, since: 200, dbl: true }), 'stop');
  assert.equal(backAct({ plain: true, playing: true, since: null, dbl: true }), 'step');
  // nothing plays: double tap = first entry as before
  assert.equal(backAct({ plain: true, playing: false, since: null, dbl: true }), 'top');
  assert.equal(backAct({ plain: true, playing: false, since: 500, dbl: false }), 'step');
  // not plain (menu, dialog, Toolbox, PIN pad, banner, full-screen player, multiview, text field): never stop
  assert.equal(backAct({ plain: false, playing: true, since: 500 }), 'step');
  // hint up but playback already ended elsewhere: a normal Back
  assert.equal(backAct({ plain: true, playing: false, since: 500 }), 'step');
});

test('backAct timing window: 80 ms .. 3 s after the Back that showed the hint', () => {
  const at = (since) => backAct({ plain: true, playing: true, since });
  assert.equal(STOP_MS, 3000);
  assert.equal(at(79), 'step'); // key repeat of an old APK
  assert.equal(at(80), 'stop');
  assert.equal(at(3000), 'stop');
  assert.equal(at(3001), 'step'); // hint gone
  assert.equal(at(null), 'step');
});

test('armAfter: hint only for a page level Back on a plain page while playing', () => {
  assert.equal(armAfter({ plain: true, playing: true, used: false }), true);
  assert.equal(armAfter({ plain: true, playing: true, used: true }), false); // an Escape handler took it (menu closed, bar hidden, dock -> grid)
  assert.equal(armAfter({ plain: false, playing: true, used: false }), false);
  assert.equal(armAfter({ plain: true, playing: false, used: false }), false);
});

test('isBackKey: Back keys never cancel the hint, other keys do', () => {
  for (const k of ['Escape', 'GoBack', 'BrowserBack']) assert.equal(isBackKey(k), true);
  for (const k of ['Enter', 'ArrowUp', 'ArrowLeft', 'ChannelUp', '5', 'MediaPlayPause']) assert.equal(isBackKey(k), false);
});

test('dblBack still works when nothing plays (unchanged rule)', () => {
  const d = dblBack();
  assert.equal(d.tap(1000, true), false);
  assert.equal(d.tap(1200, true), true);
});

test('tvnav back(): stop path wired before the first entry jump, hint on page level step, cancel listener first', () => {
  const s = src('./tvnav.js');
  const b = s.slice(s.indexOf('function back()'), s.indexOf('function backHold'));
  assert.match(b, /backAct\(/);
  assert.ok(b.indexOf("act === 'stop'") < b.indexOf("act === 'top'"));
  assert.match(b, /dbl: !list && !fs && !play && dbl\.tap/); // no first entry jump while playing
  assert.ok(b.indexOf('if (!t.dispatchEvent(ev)) return true') < b.indexOf('arm(now)')); // Escape handlers first
  assert.match(s, /function stopAll\(\) \{\s*unarm\(\);\s*if \(P\.ch && !P\.off\) stopLive\(\);\s*if \(V\.id\) V\.id = null;/);
  // cancel listener: registered before the channel number capture handler (it stops the event)
  assert.ok(s.indexOf("e.isTrusted && !e.repeat && !isBackKey(e.key) && unarm()") < s.indexOf('numKeydown(e'));
  assert.match(s.slice(s.indexOf('function backHold'), s.indexOf('function backHold') + 60), /unarm\(\)/);
  assert.match(src('./tv.css'), /\.tvhint \{[^}]*position: fixed;[^}]*pointer-events: none;/s);
  assert.match(src('./locales/en.json'), /"stopHint": "Press Back again to stop playback"/);
});

test('startLevel: TV always 1.0 unmuted, web keeps the saved level', () => {
  assert.deepEqual(startLevel(true, { volume: 0.1, muted: true }), { volume: 1, muted: false });
  assert.deepEqual(startLevel(true, null), { volume: 1, muted: false });
  assert.deepEqual(startLevel(false, { volume: 0.1, muted: true }), { volume: 0.1, muted: true });
  assert.deepEqual(startLevel(false, { volume: 3 }), { volume: 1, muted: false });
  assert.deepEqual(startLevel(false, { volume: 'x' }), { volume: 0.5, muted: false });
  assert.deepEqual(startLevel(false, null), { volume: 0.5, muted: false });
  assert.equal(keepsLevel(true), false);
  assert.equal(keepsLevel(false), true);
});

test('TV volume: no read / write of zapp.volume on TV, no volume UI on TV, web UI kept', () => {
  const p = src('./player.svelte.js');
  assert.match(p, /startLevel\(TV, TV \? null : load\('zapp\.volume'/);
  const vc = p.slice(p.indexOf("addEventListener('volumechange'"), p.indexOf("save('zapp.volume'"));
  assert.match(vc, /if \(!keepsLevel\(TV\)\) return;/);
  const bar = src('./TvBar.svelte');
  assert.doesNotMatch(bar, /setMuted|player\.mute|player\.volume/);
  const v = src('./VodPlayer.svelte');
  assert.match(v, /video\.volume = TV \? 1 : P\.volume;/);
  assert.match(v, /video\.muted = TV \? false : P\.muted;/);
  assert.match(v, /function onVolume\(\) \{\s*if \(!keepsLevel\(TV\)\) return;/);
  assert.match(v, /\{#if !TV\}\s*<!-- web only[^>]*-->\s*<button onclick=\{\(\) => \(video\.muted = !video\.muted\)\}/);
  const pl = src('./Player.svelte');
  assert.match(pl, /k === 'm' && !TV/);
  assert.match(pl, /\{#if !docked && !TV\}\s*<div\s+class="head"/); // web head (mute + slider) only off TV
  assert.doesNotMatch(src('./Toolbox.svelte'), /\.volume\s*=/);
});

test('VOD mini on TV = live side tile: one focus stop, OK full, hold menu, no mini bar buttons', () => {
  const v = src('./VodPlayer.svelte');
  assert.match(v, /data-hold=\{TV && !full \? 'ok' : undefined\}/);
  assert.match(v, /ontvok=\{\(\) => !full && expand\(\)\}/);
  assert.match(v, /ontvhold=\{miniActs\}/);
  assert.match(v, /\{#if TV && !full\}[\s\S]*?class="tvprog"[\s\S]*?\{:else\}\s*<div class="bar" class:mbar=\{!full\}>/);
  assert.match(v, /guide\.actFull[\s\S]*guide\.actStop/);
  // same side spot box as the live player (tv.css)
  const css = src('./tv.css');
  assert.match(css, /html\.tv \.player\.floating,\s*html\.tv \.vp\.mini \{[^}]*width: var\(--tvside-w\) !important;/);
  assert.match(css, /html\.tv \.player \.screen:focus-visible::after,\s*html\.tv \.vp\.mini \.stage:focus-visible::after/);
});
