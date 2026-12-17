// 1.1.3: IntroDB marks in the player. Order (chapters > IntroDB > learned length > plain jump), "none" (IntroDB says
// no intro) hides the plain guess, skipJump, learned length + any-direction correction, credits -> Next episode
// button (no countdown for IntroDB credits unless auto-skip), auto-skip off by default (kids too), one .../marks ask,
// Settings jump row + IntroDB credit, Server tab status.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import * as K from './skipmarks.js';

const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');
const DB = [
  { type: 'recap', start: 0, end: 20, src: 'introdb' },
  { type: 'intro', start: 60, end: 90, src: 'introdb' },
  { type: 'credits', start: 1500, end: 1560, src: 'introdb' },
];

test('plan: IntroDB marks keep src, jump to the DB end, beat learned + plain', () => {
  const p = K.plan({ marks: DB, ep: true, key: '5:1', learned: { '5:1': 40 } });
  assert.deepEqual(p.map((m) => [m.type, m.src, m.to]), [['recap', 'introdb', 20], ['intro', 'introdb', 90], ['credits', 'introdb', 1560]]);
  assert.equal(K.target(p[1], 58), 90); // exactly the DB end
  // chapter first when the server sends both (one per type)
  const c = K.plan({ marks: [{ type: 'intro', start: 50, end: 80, src: 'chapter' }, { type: 'intro', start: 60, end: 90, src: 'introdb' }], ep: true });
  assert.deepEqual(c.map((m) => [m.src, m.to]), [['chapter', 80]]);
  // unknown src = chapter (old servers send none)
  assert.equal(K.plan({ marks: [{ type: 'intro', start: 1, end: 30 }] })[0].src, 'chapter');
});

test('plan: learned length, then plain jump (skipJump), none hides the plain guess', () => {
  assert.deepEqual(K.plan({ marks: [], ep: true, key: '5:1', learned: { '5:1': 70 } })[0], { type: 'intro', start: 0, end: K.MANUAL_END, to: null, len: 70, src: 'learn' });
  assert.equal(K.plan({ marks: [], ep: true, jump: 45 })[0].len, 45);
  assert.equal(K.plan({ marks: [], ep: true, jump: 85 })[0].len, 60); // not a choice: default
  assert.equal(K.plan({ marks: [], ep: true })[0].len, 60);
  assert.equal(K.MANUAL_JUMP, 60);
  assert.deepEqual(K.plan({ marks: [], ep: true, none: ['intro'] }), []);
  assert.equal(K.plan({ marks: [], ep: true, none: ['intro'], key: '5:1', learned: { '5:1': 70 } })[0].src, 'learn');
  assert.equal(K.target({ to: null, len: 70 }, 12), 82); // press time + length
  assert.deepEqual(K.JUMPS, [30, 45, 60, 75, 90]);
});

test('learned store: lengths, old pairs migrate on read', () => {
  assert.equal(K.learnLen(80), 80);
  assert.equal(K.learnLen([30, 115]), 85);
  assert.equal(K.learnLen([0, 1000]), 0);
  assert.equal(K.learnLen(2), 0);
  assert.equal(K.learnLen(301), 0);
  assert.equal(K.learnLen('80'), 0);
  const n = K.learn({ '1:1': [0, 85] }, '5:1', 12, 82);
  assert.deepEqual(n, { '1:1': [0, 85], '5:1': 70 });
  // a correction back past the press = no intro: nothing stored
  assert.equal(K.learn({}, '5:1', 12, 10), null);
});

test('credits: Next episode button for IntroDB credits, countdown only for chapters or auto-skip', () => {
  const p = K.plan({ marks: DB, ep: true });
  const cr = p[2];
  assert.equal(K.creditsUp(cr, 1500, { id: 2 }, true), false); // IntroDB credits ask first
  assert.equal(K.creditsUp(cr, 1500, { id: 2 }, true, true), true); // auto-skip on
  assert.equal(K.creditsUp({ ...cr, src: 'chapter' }, 1500, { id: 2 }, true), true);
  assert.equal(K.toNext(cr, { id: 2 }), true);
  assert.equal(K.btnKey(cr, { id: 2 }), 'vod.nextEp');
  assert.equal(K.btnKey(cr, null), 'vod.skip.credits');
  // a post-credits scene follows: Skip credits (to the scene), not Next episode
  const pc = K.plan({ marks: [...DB, { type: 'postcredits', start: 1560, end: 1600, src: 'introdb' }], ep: true });
  assert.equal(pc.length, 3);
  assert.equal(pc[2].post, true);
  assert.equal(K.btnKey(pc[2], { id: 2 }), 'vod.skip.credits');
  assert.equal(K.target(pc[2], 1501), 1560);
  assert.equal(K.btnKey(p[1], { id: 2 }), 'vod.skip.intro');
});

test('auto-skip: off unless the profile turns it on (kids too), IntroDB intro when on', () => {
  const p = K.plan({ marks: DB, ep: true });
  for (const prefs of [{}, { kid: true }, { skipAuto: false }, { skipAuto: 'yes' }]) assert.equal(K.autoSkip(p, 70, new Set(), prefs.skipAuto === true), -1);
  assert.equal(K.autoSkip(p, 70, new Set(), undefined), -1);
  assert.equal(K.autoSkip(p, 70, new Set(), true), 1);
});

test('carryDone: a used button stays used when the /marks answer rebuilds the plan', () => {
  const a = K.plan({ marks: [], ep: true });
  const b = K.plan({ marks: DB, ep: true });
  assert.deepEqual([...K.carryDone(a, new Set([0]), b)], [1]);
  assert.deepEqual([...K.carryDone(a, new Set(), b)], []);
});

test('VodPlayer: one marks ask after /info, retry once when pending, never blocks', () => {
  const v = src('./VodPlayer.svelte');
  assert.match(v, /if \(ep && !rec && info && my != null\) loadMarks\(my, 0\);/);
  assert.match(v, /if \(d\.pending && n < 1\) marksT = setTimeout/);
  assert.match(v, /skipDone = carryDone\(skipP, skipDone, np\);/);
  assert.match(v, /if \(ep && toNext\(m, info\?\.next\)\) return goNext\(\);/);
  assert.match(v, /btnKey\(skipP\[skipI\], ep && info\?\.next\)/);
  assert.match(v, /jump: PR\.prefs\?\.skipJump/);
  // any seek in the window corrects (back too)
  const sk = v.slice(v.indexOf('function onSeeked'), v.indexOf('function commitLearn'));
  assert.match(sk, /pend\.e = video\.currentTime;/);
  assert.ok(!/pend\.s \+ 5/.test(sk));
  // loadMarks is not awaited in the play path
  assert.ok(!/await loadMarks/.test(v));
});

test('Settings jump row, IntroDB credit, Server tab status', () => {
  const s = src('./Settings.svelte');
  assert.match(s, /putPref\('skipJump', v\)/);
  assert.match(s, /settings\.player\.introdbCredit/);
  const en = JSON.parse(src('./locales/en.json'));
  assert.equal(en.settings.player.introdbCredit, 'Contains data from IntroDB (introdb.app), available under the ODbL.');
  for (const k of ['skipJump', 'skipJumpHint', 'skipJumpAria']) assert.ok(en.settings.player[k]);
  for (const k of ['introdb', 'introdbNone', 'introdbErr']) assert.ok(en.dash[k]);
  const d = src('./Dashboard.svelte');
  assert.match(d, /s\.introdb\.rows/);
  assert.match(d, /settings\.player\.introdbCredit/);
});
