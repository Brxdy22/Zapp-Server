import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { wakeAct, WAKE_MS } from './wake.js';

const src = (f) => readFileSync(new URL(`./${f}`, import.meta.url), 'utf8');

// dev129: onn, native live full screen, 20 s sleep: the app's onStop released the player (stopped{app} = paused here),
// the 30 s wake gate skipped it -> live stayed paused, and the empty <video> showed WebView's grey play glyph.
test('wakeAct: a native tile the app stopped while hidden restarts at any spell length', () => {
  assert.equal(wakeAct(20000, true, 2000, 1000, WAKE_MS, true), 'restart'); // 20 s sleep
  assert.equal(wakeAct(500, true, 1000, 1000, WAKE_MS, true), 'restart'); // Home and straight back
  assert.equal(wakeAct(600000, true, 2000, 1000, WAKE_MS, true), 'restart');
  assert.equal(wakeAct(20000, true, 500, 1000, WAKE_MS, true), 'none'); // user paused before leaving: kept
  assert.equal(wakeAct(20000, true, 2000, 0, WAKE_MS, true), 'none'); // never hidden: nothing to undo
  assert.equal(wakeAct(20000, false, 0, 1000, WAKE_MS, true), 'none'); // playing again already (short spell)
  // not gone: the old rules unchanged
  assert.equal(wakeAct(20000, true, 2000, 1000, WAKE_MS, false), 'none');
  assert.equal(wakeAct(20000, true, 2000, 1000), 'none');
  assert.equal(wakeAct(WAKE_MS, true, 2000, 1000), 'restart');
});

test('wake() passes the native gone state of the tile', () => {
  assert.match(src('player.svelte.js'), /wakeAct\(away, v\.paused, r\.wasPaused \? r\.pausedAt : 0, at, WAKE_MS, !!r\.nv\?\.gone\)/);
});

test('player <video> elements carry the transparent poster (no WebView default play glyph)', async () => {
  const { NOPOSTER } = await import('./tv.js');
  const b = Buffer.from(NOPOSTER.split(',')[1], 'base64');
  assert.ok(NOPOSTER.startsWith('data:image/gif;base64,'));
  assert.equal(b.subarray(0, 6).toString(), 'GIF89a');
  assert.equal(b.readUInt16LE(6), 1);
  assert.equal(b.readUInt16LE(8), 1);
  assert.ok(NOPOSTER.length < 100);
  assert.match(src('Player.svelte'), /<video bind:this=\{videos\[i\]\} poster=\{NOPOSTER\}/);
  assert.match(src('VodPlayer.svelte'), /bind:this=\{vel\}\s+poster=\{NOPOSTER\}/);
});

test('start screen: live tile flag set per new start, cleared with the slow watch (first frame / error / stop)', () => {
  const p = src('player.svelte.js');
  assert.match(p, /load = \$state\(false\)/);
  assert.match(p, /watchSlow\(i, ch\);\n\s+T\[i\]\.load = true;/);
  const un = p.slice(p.indexOf('function unslow('), p.indexOf('function watchSlow('));
  assert.match(un, /T\[i\]\.load = false/);
  const pl = src('Player.svelte');
  assert.match(pl, /\{:else if t\.load && t\.ch && !\(act && AO\.on\)\}\s*<!--[^>]*-->\s*<Loader /);
  // error / slow / blocked notes win over the start screen (earlier in the same chain)
  assert.ok(pl.indexOf('{:else if t.blocked}') < pl.indexOf('{:else if t.load'));
  const v = src('VodPlayer.svelte');
  assert.match(v, /\{#if status && !startMs && !error && !AO\.on\}\s*<!--[^>]*-->\s*<Loader /);
});

test('Loader: black, CSS-only motion (no timers, no rAF), late fade so fast starts stay plain black', () => {
  const l = src('Loader.svelte');
  assert.doesNotMatch(l, /setTimeout|setInterval|requestAnimationFrame|\$effect/);
  assert.match(l, /background: #000;/);
  assert.match(l, /pointer-events: none;/);
  assert.match(l, /animation: ldin [\d.]+s ease-out [\d.]+s forwards/);
  assert.match(l, /transform: rotate\(360deg\)/);
  const kf = l.slice(l.indexOf('@keyframes'));
  assert.doesNotMatch(kf.replace(/transform: rotate\(360deg\)/, ''), /width|height|top|left|margin/); // compositor only
});
