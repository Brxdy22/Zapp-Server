import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fullBack, nowOf, liveFull, nowNeed, nowList, NOW_RETRY } from './livefull.js';
import { engineStep, afterPaint } from './livegate.js';

// dev142: Back out of TV full screen feels instant (native stops now, hls.js after the paint; a Home card's full
// screen goes straight back Home) + the TV mini player card caption.
const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');

test('fullBack: Home (any dashboard form) -> home, live / unknown -> guide, other pages -> back', () => {
  for (const h of ['#/dashboard', '#/', '#', '#dashboard', '#/dashboard/svc/x', '#/dashboard?x=1']) assert.equal(fullBack(h), 'home', h);
  for (const h of [null, undefined, '', '#/live', '#/live/5', '#live/5', '#/live?g=1']) assert.equal(fullBack(h), 'guide', String(h));
  for (const h of ['#/movies', '#/series', '#/vod/movie/3', '#/settings', '#/recordings', '#/myzapp', '#/livex']) assert.equal(fullBack(h), 'back', h);
});

test('liveFull unchanged by dev142', () => {
  assert.equal(liveFull('#/live/12/full'), 12);
  assert.equal(liveFull('#/live/12'), null);
});

test('nowOf: airing programme + elapsed fraction, null in a gap / after the end / no list', () => {
  const l = [
    { t: 'A', s: 1000, e: 2000 },
    { t: 'B', s: 2000, e: 4000 },
  ];
  assert.deepEqual(nowOf(l, 1000), { t: 'A', f: 0 });
  assert.deepEqual(nowOf(l, 1500), { t: 'A', f: 0.5 });
  assert.deepEqual(nowOf(l, 2000), { t: 'B', f: 0 }); // the boundary belongs to the next one
  assert.deepEqual(nowOf(l, 3000), { t: 'B', f: 0.5 });
  assert.equal(nowOf(l, 4000), null);
  assert.equal(nowOf(l, 500), null);
  assert.equal(nowOf(null, 1500), null);
  assert.equal(nowOf([{ s: 0, e: 10 }], 5).t, ''); // no title: empty, not undefined
});

test('engineStep: native on/off transitions only', () => {
  const f = {};
  assert.equal(engineStep(true, null), 'native');
  assert.equal(engineStep(true, f), null);
  assert.equal(engineStep(false, f), 'web');
  assert.equal(engineStep(false, null), null);
  assert.equal(engineStep(false, undefined), null);
});

test('afterPaint: one frame, then a task (never inside the frame callback)', () => {
  const frames = [];
  const tasks = [];
  let ran = 0;
  afterPaint(() => ran++, (cb) => frames.push(cb), (cb, ms) => tasks.push([cb, ms]));
  assert.equal(frames.length, 1);
  assert.equal(tasks.length, 0);
  frames[0]();
  assert.equal(ran, 0);
  assert.deepEqual(tasks.map((x) => x[1]), [0]);
  tasks[0][0]();
  assert.equal(ran, 1);
  // no rAF (node, very old engine): a task
  const t2 = [];
  afterPaint(() => ran++, null, (cb) => t2.push(cb));
  t2[0]();
  assert.equal(ran, 2);
});

test('wiring: natSync stops native now and defers the web start; Back uses leaveFull; App passes from', () => {
  const ps = src('./player.svelte.js');
  assert.match(ps, /step === 'native'\) return playIn\(i, ch, true\)/);
  assert.match(ps, /NL\.off\(i\);\s*T\[i\]\.load = true;/);
  assert.match(ps, /afterPaint\(\(\) => r\.token === tok/);
  const pl = src('./Player.svelte');
  assert.match(pl, /else if \(P\.full\) leaveFull\(\);/);
  assert.match(pl, /if \(P\.off\) return; \/\/ stopped/);
  assert.match(pl, /class:tvmini=\{mini\}/);
  const app = src('./App.svelte');
  assert.match(app, /if \(r\.full\) r\.from = hash \|\| '#\/dashboard'/);
  assert.match(app, /\{ \.\.\.boot0\.r, from: bootList\[0\] \}/);
  const g = src('./Guide.svelte');
  assert.match(g, /P\.fullFrom = fromFor/);
  assert.match(g, /keepNow\(\)/);
});

test('mini card CSS: no :has(), no inset, video never clipped / animated', () => {
  const pl = src('./Player.svelte');
  const css = pl.slice(pl.indexOf('dev142 TV mini card'), pl.indexOf('dev113: the Cast'));
  assert.ok(css.length > 100);
  assert.doesNotMatch(css, /:has\(/);
  assert.doesNotMatch(css, /\binset:/);
  assert.doesNotMatch(css, /tvmini\s*\{[^}]*(transform|opacity|border-radius)/); // the box holding the video
  assert.match(css, /tvmini\s*\{[^}]*overflow: visible/);
});

test('1.2.0.1 mini card programme without a Live visit: nowNeed / nowList + Player wiring', () => {
  const L = { id: 5, list: [{ t: 'A', s: 1000, e: 2000 }] };
  assert.equal(nowNeed(L, 5, 1500, null), false); // the Live page's list covers it: no read
  assert.equal(nowNeed(L, 7, 1500, null), true); // another channel (Home / search / launcher start)
  assert.equal(nowNeed({ id: null, list: [] }, 5, 1500, null), true); // never on Live
  assert.equal(nowNeed(L, 5, 2500, null), true); // ran out
  assert.equal(nowNeed(L, 7, 1500, { id: 7, at: 1000 }), false); // asked a moment ago
  assert.equal(nowNeed(L, 7, 1000 + NOW_RETRY, { id: 7, at: 1000 }), true); // once a minute at most
  assert.equal(nowNeed(L, 7, 1500, { id: 8, at: 1000 }), true); // the ask was for another channel
  assert.equal(nowNeed(L, null, 1500, null), false);
  assert.deepEqual(nowList({ l: [{ t: 'A', s: 1, e: 2 }, { s: 2, e: 2 }, { t: 'C', s: 3, e: 4 }] }), [
    { t: 'A', s: 1000, e: 2000 },
    { t: 'C', s: 3000, e: 4000 },
  ]);
  assert.deepEqual(nowList(null), []);
  assert.deepEqual(nowList({ l: 'x' }), []);
  const p = src('./Player.svelte');
  // only while the mini card shows, LNOW untracked (a Live page write does not re-run it), one GET, no retry loop
  assert.match(p, /if \(!mini\) return;\s*const id = P\.ch\?\.id;\s*const t = clock;\s*if \(!untrack\(\(\) => nowNeed\(LNOW, id, t, nowAsk\)\)\) return;/);
  assert.match(p, /fetch\(`\/api\/live\/\$\{id\}\/now`\)/);
  assert.match(p, /if \(l\?\.length && P\.ch\?\.id === id\) \(LNOW\.id = id\), \(LNOW\.list = l\);/);
});
