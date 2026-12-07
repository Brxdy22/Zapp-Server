// node --test frontend/src/livechips.test.js
import test from 'node:test';
import assert from 'node:assert/strict';
import { groupKey, mergeGroups, chipOf, titleCase } from './livechips.js';

test('groupKey ignores case, accents, punctuation, spacing', () => {
  assert.equal(groupKey('NETFLIX KIDS'), groupKey('Netflix Kids'));
  assert.equal(groupKey('US | Sports'), groupKey('US Sports'));
  assert.equal(groupKey('Télé  Québec'), groupKey('tele quebec'));
  assert.notEqual(groupKey('Netflix'), groupKey('NETFLIX MOVIES'));
});

test('mergeGroups: one chip per name, first id kept, nicer casing wins', () => {
  const { chips, of } = mergeGroups([
    { id: 1, name: 'NETFLIX KIDS' },
    { id: 2, name: 'News' },
    { id: 3, name: 'Netflix Kids' },
    { id: 4, name: 'NETFLIX MOVIES' },
    { id: 5, name: 'news' },
  ]);
  assert.deepEqual(
    chips.map((c) => [c.id, c.name, c.ids]),
    [
      [1, 'Netflix Kids', [1, 3]],
      [2, 'News', [2, 5]],
      [4, 'Netflix Movies', [4]], // all caps only: title-cased (dev65)
    ],
  );
  assert.equal(chipOf(of, 3), 1);
  assert.equal(chipOf(of, 5), 2);
  assert.equal(chipOf(of, 4), 4); // not merged: its own id
  assert.equal(chipOf(of, null), null);
});

test('mergeGroups: empty / symbol-only names never merge; empty input', () => {
  const { chips } = mergeGroups([
    { id: 1, name: '' },
    { id: 2, name: '---' },
    { id: 3, name: null },
  ]);
  assert.equal(chips.length, 3);
  assert.deepEqual(mergeGroups(undefined).chips, []);
});

test('mergeGroups: an all-caps-only set keeps the first name', () => {
  const { chips } = mergeGroups([
    { id: 7, name: 'HBO' },
    { id: 8, name: 'HBO ' },
  ]);
  assert.deepEqual(chips.map((c) => c.name), ['HBO']);
});

test('titleCase: all-caps names only; initials, short words and numbers kept', () => {
  assert.equal(titleCase('NETFLIX KIDS'), 'Netflix Kids');
  assert.equal(titleCase('US | SPORTS HD'), 'US | Sports HD');
  assert.equal(titleCase('ESPN+ COLLEGE'), 'ESPN+ College');
  assert.equal(titleCase('4K MOVIES 24/7'), '4K Movies 24/7');
  assert.equal(titleCase("KIDS' CORNER"), "Kids' Corner");
  assert.equal(titleCase('ÉMISSIONS FRANÇAISES'), 'Émissions Françaises');
  assert.equal(titleCase('Sky Sports UK'), 'Sky Sports UK'); // has lowercase: untouched
  assert.equal(titleCase('BBC ONE'), 'BBC One');
  assert.equal(titleCase(''), '');
  assert.equal(titleCase('---'), '---');
});

test('titleCase: league initials stay upper case (dev132)', () => {
  assert.equal(titleCase('NCAAM BASKETBALL'), 'NCAAM Basketball');
  assert.equal(titleCase('NCAAW | NCAAF | NCAAB'), 'NCAAW | NCAAF | NCAAB');
  assert.equal(titleCase('NCAA SPORTS'), 'NCAA Sports');
  assert.equal(titleCase('WNBA LEAGUE PASS'), 'WNBA League Pass');
  assert.equal(titleCase('MLS SEASON PASS'), 'MLS Season Pass');
});
