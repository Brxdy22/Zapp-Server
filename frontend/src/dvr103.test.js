// node --test frontend/src/dvr103.test.js : dev103 DVR series rules: the series dialog's state machine (Cancel
// first, New episodes by default, no Create without a title / guide data, Back = Cancel, stop keeps "remove
// upcoming" on), the rule lookup by title (guide menu: Record series / Stop recording series), the guide header
// parse, optimistic rule edits, focus after a rule card leaves, and the wiring (Guide hold-OK menu, Toolbox,
// Recordings Series rules row, strings).
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { DEFAULT_FOCUS, parseRules, rulesOfItems, ruleFor, seriesOk, applyRulePend } from './dvrcore.js';
import { seriesInit, seriesStep as dlgStep, seriesCan } from './dvrseries.js';
import { ruleNextFocus } from './reclist.js';
const dlgInit = (kind, data) => seriesInit(data);

const read = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');

test('series dialog: Cancel first, New episodes default, preview, Back = Cancel', () => {
  assert.equal(DEFAULT_FOCUS.series, 'cancel');
  let s = dlgInit('series', { title: 'Quiz', ch: 1 }, 0);
  assert.deepEqual([s.focus, s.mode, s.prev, s.title, s.done], ['cancel', 'new', null, 'Quiz', null]);
  assert.equal(dlgStep(s, 'close').done, 'cancel'); // Esc / Back
  s = dlgStep(s, 'preview', { count: 3, next: [], epg: true });
  s = dlgStep(s, 'mode', 'all');
  assert.equal(s.mode, 'all');
  assert.equal(s.prev, null); // a new preview is on its way
  assert.equal(dlgStep(s, 'mode', 'x').mode, 'all');
  assert.equal(dlgStep(s, 'answer', 'stop').done, null); // not a create dialog choice
  assert.equal(dlgStep(s, 'answer', 'create').done, 'create');
  assert.equal(dlgStep(s, 'answer', 'cancel').done, 'cancel');
  const done = dlgStep(s, 'answer', 'create');
  assert.equal(dlgStep(done, 'answer', 'cancel').done, 'create'); // finished: a late press changes nothing
  assert.equal(dlgStep(s, 'tick', 9e12), s); // no countdown
});

test('series dialog: no Create without a title or guide data; the player gets the title from the preview', () => {
  let p = dlgInit('series', { ch: 1 }, 0); // live player: no title yet
  assert.equal(seriesCan(p), false);
  assert.equal(dlgStep(p, 'answer', 'create').done, null);
  p = dlgStep(p, 'preview', { title: 'On now', count: 2, next: [], epg: true });
  assert.equal(p.title, 'On now');
  assert.equal(dlgStep(p, 'answer', 'create').done, 'create');
  const none = dlgStep(dlgInit('series', { ch: 1 }, 0), 'preview', { none: true, count: 0, next: [] });
  assert.equal(dlgStep(none, 'answer', 'create').done, null);
  const noEpg = dlgStep(dlgInit('series', { title: 'X', ch: 1 }, 0), 'preview', { epg: false, count: 0, next: [] });
  assert.equal(dlgStep(noEpg, 'answer', 'create').done, null);
  const zero = dlgStep(dlgInit('series', { title: 'X', ch: 1 }, 0), 'preview', { epg: true, count: 0, next: [] });
  assert.equal(dlgStep(zero, 'answer', 'create').done, 'create'); // nothing yet: the rule keeps looking
});

test('stop series dialog: upcoming on by default, toggles, Stop / Cancel only', () => {
  let s = dlgInit('series', { stop: { id: 'abc' }, title: 'Quiz' }, 0);
  assert.deepEqual([s.focus, s.upcoming], ['cancel', true]);
  s = dlgStep(s, 'upcoming');
  assert.equal(s.upcoming, false);
  assert.equal(dlgStep(s, 'answer', 'create').done, null);
  assert.equal(dlgStep(s, 'answer', 'stop').done, 'stop');
  assert.equal(dlgStep(s, 'close').done, 'cancel');
});

test('rule lookup by title: any case, channel pinned or all, contains rules', () => {
  const rules = [{ title: 'Quiz Night', ch: 1, id: 'a', mode: 'new', tm: 'exact' }, { title: 'news', ch: 0, id: 'b', mode: 'all', tm: 'contains' }];
  assert.equal(ruleFor(rules, 'quiz night ', 1).id, 'a');
  assert.equal(ruleFor(rules, 'Quiz Night', 2), null); // pinned to channel 1
  assert.equal(ruleFor(rules, 'Quiz', 1), null); // exact: the whole title
  assert.equal(ruleFor(rules, 'Late News Tonight', 7).id, 'b');
  assert.equal(ruleFor(rules, '', 1), null);
  assert.equal(ruleFor(null, 'Quiz Night', 1), null);
  assert.equal(seriesOk({ title: 'X' }), true);
  assert.equal(seriesOk({ title: '  ' }), false);
  assert.equal(seriesOk({ title: 'X', none: true }), false); // a gap / no-information cell
  assert.equal(seriesOk(null), false);
  const many = Array.from({ length: 200 }, (_, i) => ({ title: `Show ${i}`, ch: i % 7, id: `r${i}`, mode: 'all', tm: 'exact' }));
  const t = performance.now();
  for (let i = 0; i < 1000; i++) ruleFor(many, 'Show 199', 3);
  assert.ok(performance.now() - t < 100, 'menu lookup must stay instant');
});

test('guide header + list items -> rules; junk ignored', () => {
  assert.equal(parseRules(null), null);
  assert.equal(parseRules('x'), null);
  assert.deepEqual(parseRules('[["Quiz",1,"abc","new","exact"],["Caf\\u00e9",0,"d","all","contains"],[1,2],["",1,"z"]]'), [
    { title: 'Quiz', ch: 1, id: 'abc', mode: 'new', tm: 'exact' },
    { title: 'Café', ch: 0, id: 'd', mode: 'all', tm: 'contains' },
  ]);
  assert.deepEqual(parseRules('[]'), []);
  assert.deepEqual(rulesOfItems([{ id: 'a', title: 'Q', ch: null, mode: 'all', title_mode: 'exact' }, { id: 'b', title: 'd', desc: true }]), [
    { title: 'Q', ch: 0, id: 'a', mode: 'all', tm: 'exact' },
  ]);
});

test('optimistic rules: added shows, removed hides, both expire', () => {
  const base = [{ id: 'a', title: 'A' }];
  const pend = { add: new Map([['b', { id: 'b', title: 'B', until: 100 }]]), gone: new Map([['a', { until: 100 }]]) };
  assert.deepEqual(applyRulePend(base, pend, 50).map((r) => r.id), ['b']);
  assert.deepEqual(applyRulePend(base, pend, 150).map((r) => r.id), ['a']);
  assert.deepEqual(applyRulePend([{ id: 'b', title: 'B' }], { add: pend.add, gone: new Map() }, 50).length, 1); // no twin
});

test('focus after a rule card leaves: next, else previous, else none', () => {
  assert.equal(ruleNextFocus(['a', 'b', 'c'], 'b'), 'c');
  assert.equal(ruleNextFocus(['a', 'b', 'c'], 'c'), 'b');
  assert.equal(ruleNextFocus(['a'], 'a'), null);
  assert.equal(ruleNextFocus(['a'], 'x'), null);
});

test('wiring: guide menu, toolbox, dialog, recordings row', () => {
  const g = read('./Guide.svelte');
  assert.match(g, /if \(DV\.ok && seriesOk\(prog\)\)/);
  assert.match(g, /tt\('guide\.recSeriesStop'\)/);
  assert.match(g, /openSeries\(\{ title: prog\.title, ch: ch\.id, channel: ch\.name \}\)/);
  const tb = read('./Toolbox.svelte');
  assert.match(tb, /openSeries\(\{ ch: ch\.id, channel: ch\.name \}\)/);
  const d = read('./DvrDialog.svelte');
  assert.match(d, /data-k="cancel" onclick=\{\(\) => finish\('cancel'\)\}/);
  assert.match(d, /role="radio" aria-checked=\{st\.mode === 'new'\}/);
  assert.match(d, /role="checkbox" aria-checked=\{st\.upcoming\}/);
  assert.match(d, /if \(SER && !STOP\) preview\(\)/);
  const rec = read('./Recordings.svelte');
  assert.match(rec, /fetch\('\/api\/dvr\/rules'\)/);
  assert.match(rec, /if \(\+\+n % 2 === 0\) load\(false\)/); // the 30 s re-read while recording never re-reads rules
  assert.match(rec, /data-rule=\{r\.id\}/);
  assert.match(rec, /ontvhold=\{\(e\) => ruleHold\(e, r\)\}/);
  assert.match(rec, /role="checkbox" aria-checked=\{upc\}/);
  assert.match(rec, /let upc = \$state\(true\)/); // also remove upcoming: on
  assert.match(rec, /ruleNextFocus\(rules\.map/);
  assert.match(rec, /\{#if !KID && rules/); // kids: no rules row
  const dv = read('./dvr.svelte.js');
  assert.match(dv, /x-zapp-dvr-rules/);
  assert.doesNotMatch(dv, /call\('(POST|DELETE)', ['`]\/api\/dvr\/rules/); // writes + preview: lazy dvrrules.js (dev105: a cut rules header may GET the list)
  assert.match(read('./dvrrules.js'), /\?upcoming=\$\{upcoming \? 1 : 0\}/);
  assert.doesNotMatch(dv.slice(dv.indexOf('dev103 series rules')), /setInterval|setTimeout/); // no polling of its own
});

test('strings', () => {
  const en = JSON.parse(read('./locales/en.json'));
  for (const k of ['recSeries', 'recSeriesStop']) assert.ok(en.guide[k], k);
  assert.ok(en.tools.recSeries);
  for (const k of ['title', 'new', 'all', 'looking', 'countMore', 'none', 'noEpg', 'noTitle', 'failed', 'create', 'stopTitle', 'stopText', 'upcoming', 'stop'])
    assert.ok(en.dvr.series[k], k);
  assert.ok(en.dvr.series.count.one && en.dvr.series.count.other);
  for (const k of ['ruleOn', 'ruleExists', 'ruleOff']) assert.ok(en.dvr.toast[k], k);
  for (const k of ['rules', 'rulesEmpty', 'ruleNew', 'ruleAll', 'ruleAnyCh', 'ruleCounts', 'ruleDel', 'ruleDelTitle', 'ruleDelText', 'ruleDelUp', 'ruleAria', 'seriesTag'])
    assert.ok(en.recs[k], k);
});
