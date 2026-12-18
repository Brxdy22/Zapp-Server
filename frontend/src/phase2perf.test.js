// node --test frontend/src/phase2perf.test.js (1.1.5-dev4 Phase 2 chunk E, released in 1.2: TV start weight, play queue, lazy strings)
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { SHELL, splitEn } from './i18n-shell.js';

const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');

test('guide / player strings are lazy sections; only stored main-bundle keys stay in the shell', () => {
  assert.ok(!SHELL.includes('guide') && !SHELL.includes('player'));
  const { main, parts } = splitEn(JSON.parse(src('./locales/en.json')));
  assert.ok(parts.guide && parts.player); // own lazy chunks (en-guide / en-player), need() / miss() load them
  assert.ok(main['player.err'] && main['player.failed'] && main['guide.loadChannels']);
  assert.equal(parts.player.err, undefined);
});

test('play before the Player mounts: queued per tile, mount asked, replayed by attach, dropped by a stop', () => {
  const p = src('./player.svelte.js');
  const play = p.slice(p.indexOf('export function playIn('), p.indexOf('const my = prep('));
  assert.match(play, /if \(!video\) \{[^}]*want\[i\] = \{ ch, rebuild \};[^}]*dispatchEvent\(new Event\(NEED_PLAYER\)\)/s);
  const att = p.slice(p.indexOf('export function attach('), p.indexOf('// Jump recorder'));
  assert.match(att, /const w = want\[i\];\s*if \(w\) \(want\[i\] = null\), setTimeout\(\(\) => R\[i\]\.video && playIn\(i, w\.ch, w\.rebuild\)\)/);
  const stop = p.slice(p.indexOf('function stopHls('), p.indexOf('function stopHls(') + 200);
  assert.match(stop, /want\[i\] = null/);
});

test('TV preload: TvHome chunk + its strings only on a Home start', () => {
  const v = src('../vite.config.js');
  assert.match(v, /find\(\/\[\\\\\/\]src\[\\\\\/\]TvHome\\\.svelte\$\/\)/);
  const re = new RegExp(JSON.parse(v.match(/const TV_HOME_RE = ('[^']*')/)[1].replace(/^'|'$/g, '"')));
  for (const h of ['', '#', '#/', '#/dashboard', '#/dashboard/server', '#/dashboard?x=1']) assert.ok(re.test(h), h);
  for (const h of ['#/live', '#/live/5/full', '#/movies', '#/dashboardx']) assert.ok(!re.test(h), h);
});

test('perf marks: one inline guard, the rest only with ?perf=1', () => {
  const v = src('../vite.config.js');
  assert.match(v, /\/\[\?&\]perf=1\(&\|\$\)\/\.test\(location\.search\)&&/);
  const pf = src('../public/perf.js');
  for (const n of ['start', 'home-paint', 'first-focus', 'guide-paint']) assert.ok(pf.includes(`'${n}'`), n);
  assert.doesNotMatch(pf, /fetch\(|sendBeacon|XMLHttpRequest/); // console only
});
