// node --test frontend/src/dvr101.test.js : dev101 DVR S6 TV focus pass: focus order of the Recordings page, where
// the focus goes after a card leaves (never <body>), first focus, OK / menu actions per status (kids: Play only),
// Recordings as a rail page (Back -> rail), and the D-pad wiring of the page, the delete confirm and the consent
// dialogs (safe default, Back = safe choice, focus trapped, 10-foot type).
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { group, order, nextFocus, firstGroup, okAct, cardActs, KEYS, CAP } from './reclist.js';
import { isRoot } from './tvnav-core.js';

const read = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');
const r = (id, status, start) => ({ id, status, start, end: start + 1800, title: `T${id}`, kid_ok: false });
const cap = { live: CAP, done: CAP, sched: CAP };

test('focus order: In progress, Recorded, Scheduled, each capped', () => {
  const g = group([r(1, 'completed', 100), r(2, 'recording', 50), r(3, 'scheduled', 900), r(4, 'stopped', 200), r(5, 'recording', 40)]);
  assert.deepEqual(KEYS, ['live', 'done', 'sched']);
  assert.deepEqual(order(g, cap), [5, 2, 4, 1, 3]);
  assert.deepEqual(order(g, { live: 1, done: 1, sched: 1 }), [5, 4, 3]);
  assert.deepEqual(order(group([]), cap), []);
});

test('first focus: first card of In progress, else Recorded, else Scheduled, else header (null)', () => {
  assert.equal(firstGroup(group([r(1, 'completed', 1), r(2, 'recording', 2)])), 'live');
  assert.equal(firstGroup(group([r(1, 'scheduled', 1), r(2, 'failed', 2)])), 'done');
  assert.equal(firstGroup(group([r(1, 'scheduled', 1)])), 'sched');
  assert.equal(firstGroup(group([])), null);
  assert.equal(firstGroup(null), null);
});

test('next focus after a card leaves: next in row, else previous, else next group, else group above, else header', () => {
  const g = group([r(1, 'completed', 300), r(2, 'completed', 200), r(3, 'completed', 100), r(4, 'scheduled', 900), r(5, 'recording', 10)]);
  // rows: live [5], done [1, 2, 3], sched [4]
  assert.equal(nextFocus(g, cap, 1), 2); // next in the row
  assert.equal(nextFocus(g, cap, 3), 2); // last of the row: the one before
  assert.equal(nextFocus(g, cap, 5), 1); // only card of In progress: first of Recorded
  assert.equal(nextFocus(g, cap, 4), 1); // only card of Scheduled (bottom): first of the group above (Recorded)
  const g2 = group([r(4, 'scheduled', 900), r(5, 'recording', 10)]);
  assert.equal(nextFocus(g2, cap, 4), 5); // nothing below: up to In progress
  assert.equal(nextFocus(group([r(9, 'completed', 1)]), cap, 9), null); // last card: header
  assert.equal(nextFocus(g, cap, 77), null); // unknown id
  // a capped row: the next card is the next one shown, not one behind "More"
  assert.equal(nextFocus(g, { live: 1, done: 2, sched: 1 }, 2), 1);
});

test('OK: plays when playable, else the menu (scheduled / failed / no file)', () => {
  assert.equal(okAct(r(1, 'completed', 1), true), 'play');
  assert.equal(okAct(r(1, 'recording', 1), true), 'play');
  assert.equal(okAct(r(1, 'scheduled', 1), false), 'menu');
  assert.equal(okAct(r(1, 'failed', 1), false), 'menu');
});

test('card menu per status, fixed order; kids: Play only', () => {
  assert.deepEqual(cardActs(r(1, 'recording', 1), true, false), ['play', 'stop', 'extend', 'kidOn']);
  assert.deepEqual(cardActs({ ...r(1, 'completed', 1), kid_ok: true }, true, false), ['play', 'kidOff', 'delete']);
  assert.deepEqual(cardActs(r(1, 'scheduled', 1), false, false), ['cancel', 'kidOn']);
  assert.deepEqual(cardActs(r(1, 'failed', 1), false, false), ['kidOn', 'delete']);
  assert.deepEqual(cardActs(r(1, 'completed', 1), true, true), ['play']);
  assert.deepEqual(cardActs(r(1, 'scheduled', 1), false, true), []);
});

test('150 cards: order + next focus well under a frame', () => {
  const rows = Array.from({ length: 150 }, (_, i) => r(i + 1, ['completed', 'recording', 'scheduled'][i % 3], i * 60));
  const g = group(rows);
  const t0 = performance.now();
  for (let i = 0; i < 100; i++) nextFocus(g, cap, (i % 150) + 1), order(g, cap);
  assert.ok((performance.now() - t0) / 100 < 5, 'per call');
});

test('Recordings is a rail page: Back from its content goes to the rail first', () => {
  assert.equal(isRoot('#/recordings'), true);
  assert.equal(isRoot('#/recordings/'), true);
  assert.equal(isRoot('#/vod/rec/3/play'), false);
});

test('wiring: one focus stop per card, rows, first focus, hold / menu key, focus kept after edits', () => {
  const s = read('./Recordings.svelte');
  assert.match(s, /tabindex=\{TV \? 0 : -1\}/);
  assert.match(s, /data-hold=\{TV \? '' : undefined\}/); // short OK = click, long = tvhold
  assert.match(s, /ontvhold=\{\(e\) => hold\(e, it, can\)\}/);
  assert.match(s, /e\.key === 'ContextMenu'/);
  assert.match(s, /oncontextmenu=/);
  assert.match(s, /data-nav-row=\{TV \? '' : undefined\}/);
  assert.match(s, /data-nav-first=\{isFirst \? '' : undefined\}/);
  assert.match(s, /<h1 tabindex="-1" data-nav-first=\{items && !total && !rules\?\.length \? '' : undefined\}>/); // dev103: rules row first
  assert.match(s, /openActs\(anchor, cardActs\(it, can, KID\)/);
  assert.match(s, /nextFocus\(g, cap, it\.id\)/);
  assert.match(s, /if \(mine\) refocus\(nx\)/);
  assert.match(s, /TV && list\.length > cap\[k\]/); // More is the row's last stop on TV
  assert.match(s, /:global\(html\.tv\) \.acts \{\s*display: none;/);
  assert.match(s, /querySelector\('\[data-k="cancel"\]'\)\?\.focus/); // delete: default focus Cancel
  assert.doesNotMatch(s, /addEventListener\('keydown'/); // no per-key page work (tvnav moves the focus)
});

test('consent dialogs: safe default, Back keys = safe choice, trapped (Tab too), held OK ignored, big countdown', () => {
  const d = read('./DvrDialog.svelte');
  assert.match(d, /e\.key === 'Escape' \|\| e\.key === 'GoBack' \|\| e\.key === 'BrowserBack'/);
  assert.match(d, /e\.key === 'Tab'\) \{/);
  assert.match(d, /e\.key === 'Enter' && e\.repeat/);
  assert.match(d, /:global\(html\.tv\) \.count \{\s*font-size: 1\.6rem;/);
  assert.match(d, /data-k="cancel" onclick/);
  assert.match(d, /data-k="skip" onclick/);
  const c = read('./dvrcore.js');
  assert.match(c, /focus/); // dlgInit picks the safe button (tested in dvr97)
});

test('TV sizes: guide dot, OSD dot inside the safe area, toast above the overscan edge', () => {
  assert.match(read('./Guide.svelte'), /:global\(html\.tv\) \.prog\.rec::before \{\s*width: 10px;/);
  assert.match(read('./Player.svelte'), /\.player\.tvfs \.recdot \{\s*top: max\(10px, 6vh\);/);
  assert.match(read('./App.svelte'), /:global\(html\.tv\) \.dvrmsg \{\s*bottom: max\(24px, 7vh\);/);
});

test('strings', () => {
  const en = JSON.parse(read('./locales/en.json'));
  assert.ok(en.recs.kidAllow && en.recs.kidHide && en.recs.watchLive);
});
