// dev94: trailer layout (whole 16:9 frame, buttons under it, quick first fade) + Toolbox picture chips
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { idleClock, idleTick, idleAct, IDLE_MS, FIRST_MS } from './trailer.js';

const src = (p) => readFileSync(new URL(p, import.meta.url), 'utf8');

test('first fade FIRST_MS (1.5-2 s) after the video plays, later fades after IDLE_MS', () => {
  assert.ok(FIRST_MS >= 1500 && FIRST_MS <= 2000);
  const c = idleClock(10000, FIRST_MS);
  assert.equal(idleTick(c, 10000 + FIRST_MS - 100), 100);
  assert.equal(idleTick(c, 10000 + FIRST_MS), 0);
  assert.equal(c.idle, true);
  assert.equal(idleAct(c, 10000 + FIRST_MS + 50), true); // activity brings them back
  assert.equal(idleTick(c, 10000 + FIRST_MS + 50 + IDLE_MS - 1), 1); // next fade after the full IDLE_MS
  assert.equal(idleClock(5).last, 5); // default: unchanged dev87 clock
  const tr = src('./Trailer.svelte');
  assert.match(tr, /idleClock\(now\(\), FIRST_MS\)/);
  assert.match(tr, /tm = setTimeout\(tick, FIRST_MS\)/);
});

test('Trailer.svelte: whole frame (16:9 box, no cover scale), controls are row items', () => {
  const s = src('./Trailer.svelte');
  assert.doesNotMatch(s, /scale\(1\.12\)|177\.78cqh|container-type: size/);
  assert.match(s, /\.tr \{[^}]*height: var\(--trh[^}]*aspect-ratio: 16 \/ 9/);
  assert.match(s, /\.trctl \{\s*display: contents;/);
  assert.match(s, /class="tr"[^>]*inert aria-hidden="true"/);
});

test('Title.svelte: trail layout, buttons out of .info and under the frame, Pause / Mute lead the row', () => {
  const s = src('./Title.svelte');
  assert.match(s, /class:trail=\{trShow\}/);
  const info = s.slice(s.indexOf('<div class="info">'), s.indexOf('<div class="actions"'));
  assert.doesNotMatch(info, /class="actions"|class="crew"/);
  const acts = s.slice(s.indexOf('<div class="actions"'), s.indexOf('<button class="play" data-nav-first'));
  assert.match(acts, /\{#await import\('\.\/Trailer\.svelte'\)/); // first in the row, before Play
  assert.match(s, /--trh: min\(56\.25cqw, calc\(100 \* var\(--vh, 1dvh\) - 112px\)\)/);
  assert.match(s, /\.hero\.hush \.shade,\s*\.hero\.hush \.back \{\s*opacity: 0;/); // Back fades with the details
  assert.match(s, /container-type: inline-size/);
  assert.match(s, /\.hero\.trail \.actions \{\s*grid-row: 2;/);
  assert.match(s, /\.hero\.trail \.inner \{\s*grid-template-rows: var\(--trh\)/);
  assert.match(s, /\.hero\.trail \.bg \{[^}]*object-fit: contain/);
  assert.match(src('./tv.css'), /html\.tv \.hero \{\s*--vh: calc\(1dvh \/ var\(--tvzoom, 1\)\);/);
});

test('Toolbox: picture cycle is a small title-row icon, chips in even grids', () => {
  const s = src('./Toolbox.svelte');
  assert.doesNotMatch(s, /class="wide" onclick=\{\(\) => pickAspect/);
  assert.match(s, /<div class="head">\s*<b>\{t\('tools\.aspect'\)\}<\/b>[\s\S]*?class="cyc"\s+onclick=\{\(\) => pickAspect\(nextMode\(aspect\)\)\}\s+aria-label=\{t\('tools\.aspectNext'/);
  assert.match(s, /<div class="row chips" style="--n:3">\s*\{#each MODES/);
  assert.match(s, /style="--n:\{SLEEPS\.length\}"/);
  assert.match(s, /style="--n:\{PRESETS\.length\}"/);
  // the docked live tile's open toolbox paints over the seek bar (z 4), not under it
  assert.match(src('./Player.svelte'), /\.trk:focus-within \{\s*z-index: 5;/);
  assert.match(s, /\.row\.chips \{\s*display: grid;\s*grid-template-columns: repeat\(var\(--n, 3\), minmax\(0, 1fr\)\);/);
});
