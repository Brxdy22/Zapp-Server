// dev112: skip intro / recap / credits: plan (chapter marks, learned intro, plain +85 s guess), the show / hide /
// grace state machine, auto-skip once, credits -> Up Next, learned store caps, wiring of VodPlayer / Settings / i18n.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import * as K from './skipmarks.js';

const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');
const MK = [
  { type: 'recap', start: 0, end: 20 },
  { type: 'intro', start: 60, end: 90 },
  { type: 'credits', start: 1500, end: 1560 },
];

test('plan: chapter marks, learned intro, plain guess', () => {
  const p = K.plan({ marks: MK, ep: true, key: '5:1', learned: { '5:1': [30, 115] } });
  assert.deepEqual(p.map((m) => [m.type, m.src, m.to]), [['recap', 'chapter', 20], ['intro', 'chapter', 90], ['credits', 'chapter', 1560]]);
  // 1.1.3: learned = a length from the press (old [start, end] read as end - start), in the first 3 min
  const l = K.plan({ marks: [], ep: true, key: '5:1', learned: { '5:1': [30, 115] } });
  assert.deepEqual(l, [{ type: 'intro', start: 0, end: K.MANUAL_END, to: null, len: 85, src: 'learn' }]);
  const g = K.plan({ marks: undefined, ep: true, key: '5:2', learned: { '5:1': [30, 115] } });
  assert.deepEqual(g, [{ type: 'intro', start: 0, end: K.MANUAL_END, to: null, len: K.MANUAL_JUMP, src: 'manual' }]);
  assert.deepEqual(K.plan({ marks: [], ep: false }), []); // movie without marks: nothing, no cost
  assert.deepEqual(K.plan({ marks: [{ type: 'x', start: 0, end: 5 }, { type: 'intro', start: 9, end: 3 }, null] }), []);
});

test('showing: grace before, hide at end, done stays hidden', () => {
  const p = K.plan({ marks: MK });
  const done = new Set();
  assert.equal(K.showing(p, 54, done), -1);
  assert.equal(K.showing(p, 55, done), 1); // 5 s grace before the intro
  assert.equal(K.showing(p, 89.4, done), 1);
  assert.equal(K.showing(p, 89.6, done), -1); // auto-hide at the range end
  assert.equal(K.showing(p, 3, done), 0);
  done.add(0);
  assert.equal(K.showing(p, 3, done), -1);
  assert.equal(K.showing(p, NaN, done), -1);
});

test('auto-skip: marked intro only, once', () => {
  const p = K.plan({ marks: MK, ep: true });
  const done = new Set();
  assert.equal(K.autoSkip(p, 70, done, false), -1); // setting off (default)
  assert.equal(K.autoSkip(p, 59, done, true), -1); // grace is not the intro
  assert.equal(K.autoSkip(p, 60, done, true), 1);
  done.add(1);
  assert.equal(K.autoSkip(p, 70, done, true), -1); // seek back into it: plays
  const g = K.plan({ marks: [], ep: true });
  assert.equal(K.autoSkip(g, 10, new Set(), true), -1); // never on a guess
  assert.equal(K.autoSkip(K.plan({ marks: [], ep: true, key: '1:1', learned: { '1:1': [0, 80] } }), 10, new Set(), true), -1);
});

test('credits: Up Next countdown when on and a next episode exists, else Skip credits', () => {
  const m = MK[2];
  assert.equal(K.creditsUp(m, 1499, { id: 2 }, true), false);
  assert.equal(K.creditsUp(m, 1500, { id: 2 }, true), true);
  assert.equal(K.creditsUp(m, 1500, null, true), false);
  assert.equal(K.creditsUp(m, 1500, { id: 2 }, false), false);
  assert.equal(K.target(K.plan({ marks: MK })[2], 1501), 1560);
  assert.equal(K.target({ to: null }, 40), 40 + K.MANUAL_JUMP);
  assert.equal(K.target({ to: null, len: 45 }, 40), 85);
});

test('learn: ints, rules, newest kept, capped', () => {
  assert.deepEqual(K.learn(null, '5:1', 30.4, 115.6), { '5:1': 86 }); // 1.1.3: the length
  assert.equal(K.learn({}, '', 0, 85), null);
  assert.equal(K.learn({}, '5:1', 0, 1000), null); // past 15 min
  assert.equal(K.learn({}, '5:1', 10, 400), null); // longer than 5 min
  assert.equal(K.learn({}, '5:1', 50, 40), null);
  assert.equal(K.learn({}, '5:1', 50, 53), null); // < 5 s
  const m = {};
  for (let i = 1; i <= K.LEARN_MAX; i++) m[`${i}:1`] = [0, 85];
  const n = K.learn(m, '1:1', 5, 90); // existing key moves to the end
  assert.equal(Object.keys(n).at(-1), '1:1');
  const o = K.learn(n, '999:1', 0, 85);
  assert.equal(Object.keys(o).length, K.LEARN_MAX);
  assert.ok(!('2:1' in o)); // oldest dropped
  assert.equal(K.learnKey(5, 1), '5:1');
  assert.equal(K.learnKey(5, 0), '5:0');
  assert.equal(K.learnKey(null, 1), '');
  assert.equal(K.learnKey(5, null), '');
});

test('VodPlayer wiring: one plan per title, TV OK, Back untouched, no extra request', () => {
  const v = src('./VodPlayer.svelte');
  assert.match(v, /info = d;\n\s+dur = d\.duration \|\| 0;\n\s+skipInit\(my\);/);
  assert.match(v, /function onTime\(\) \{\n\s+cur = video\.currentTime;\n\s+skipTick\(cur\);/);
  assert.match(v, /k === 'Enter' && !e\.repeat && sm && sm\.to != null\) return \(doSkip\(\), true\)/);
  assert.equal(v.match(/\/marks`/g).length, 1); // 1.1.3: one .../marks ask per episode (see skip113.test.js)
  assert.match(v, /class="skipb"/);
  assert.match(v, /\(ended \|\| credits\) && info\?\.next/);
  // Escape (Back) handling comes before the skip / OK lines and was not changed
  const tk = v.slice(v.indexOf('function tvKey'), v.indexOf('function key(e)'));
  assert.ok(tk.indexOf("k === 'Escape'") < tk.indexOf('doSkip'));
  assert.match(v, /PR\.prefs\?\.skipBtn !== false/);
  assert.match(v, /PR\.prefs\?\.skipAuto === true/);
});

test('Settings rows + i18n keys', () => {
  const s = src('./Settings.svelte');
  assert.match(s, /putPref\('skipBtn', PR\.prefs\?\.skipBtn === false\)/);
  assert.match(s, /putPref\('skipAuto', PR\.prefs\?\.skipAuto !== true\)/);
  const en = JSON.parse(src('./locales/en.json'));
  for (const k of ['intro', 'recap', 'credits']) assert.ok(en.vod.skip[k]);
  for (const k of ['skipBtn', 'skipBtnHint', 'skipAuto', 'skipAutoHint']) assert.ok(en.settings.player[k]);
  assert.equal(K.labelKey('credits'), 'vod.skip.credits');
  assert.equal(K.labelKey('bogus'), 'vod.skip.intro');
});
