// node --test frontend/src/tracks.test.js
import test from 'node:test';
import assert from 'node:assert/strict';
import { norm, sameLang, pickAudio, pickSub, prefOf, label, parseVtt, langName, langOptions, LANGS } from './tracks.js';

test('norm / sameLang: 639-1, 639-2 B/T, regions, undetermined', () => {
  assert.equal(norm('eng'), 'en');
  assert.equal(norm('ENG'), 'en');
  assert.equal(norm('ger'), 'de');
  assert.equal(norm('deu'), 'de');
  assert.equal(norm('en-US'), 'en');
  assert.equal(norm('pt_BR'), 'pt');
  assert.equal(norm('und'), '');
  assert.equal(norm(''), '');
  assert.equal(norm(null), '');
  assert.equal(norm('xyz'), 'xyz');
  assert.ok(sameLang('fre', 'fr'));
  assert.ok(sameLang('fra', 'fre'));
  assert.ok(!sameLang('', ''));
  assert.ok(!sameLang('en', 'es'));
});

test('pickAudio: pref, then default flag, then first', () => {
  const l = [{ lang: 'eng' }, { lang: 'spa', default: true }, { lang: 'fre' }];
  assert.equal(pickAudio(l, 'fr'), 2);
  assert.equal(pickAudio(l, ''), 1);
  assert.equal(pickAudio(l, 'de'), 1);
  assert.equal(pickAudio([{ lang: 'eng' }], 'de'), 0);
  assert.equal(pickAudio([], 'en'), 0);
  assert.equal(pickAudio(undefined, 'en'), 0);
});

test('pickSub: off, any, language with full over forced', () => {
  const l = [{ lang: 'eng', forced: true }, { lang: 'spa' }, { lang: 'eng' }, { lang: 'ger', default: true }];
  assert.equal(pickSub(l, ''), -1);
  assert.equal(pickSub(l, 'en'), 2);
  assert.equal(pickSub(l, 'es'), 1);
  assert.equal(pickSub(l, 'it'), -1);
  assert.equal(pickSub(l, 'on'), 3);
  assert.equal(pickSub([{ lang: 'eng', forced: true }], 'en'), 0);
  assert.equal(pickSub([{ lang: 'eng', forced: true, default: true }, { lang: 'x' }], 'on'), 0);
  assert.equal(pickSub([], 'on'), -1);
});

test('prefOf', () => {
  assert.equal(prefOf(null), '');
  assert.equal(prefOf({ lang: 'eng' }), 'en');
  assert.equal(prefOf({ lang: '' }), 'on');
  assert.equal(prefOf({ lang: 'und' }), 'on');
});

test('langName / label / options', () => {
  assert.equal(langName('eng'), 'English');
  assert.equal(langName('ger', 'de'), 'Deutsch');
  assert.equal(langName(''), '');
  assert.equal(label({ lang: 'eng', title: '' }), 'English');
  assert.equal(label({ lang: 'eng', title: 'English SDH' }), 'English SDH');
  assert.equal(label({ lang: 'eng', title: 'Commentary' }), 'English · Commentary');
  assert.equal(label({ lang: '', title: '' }), '');
  const o = langOptions('en');
  assert.equal(o.length, LANGS.length);
  assert.equal(langOptions('en'), o); // cached
  for (let k = 1; k < o.length; k++) assert.ok(o[k - 1].name.localeCompare(o[k].name, 'en') <= 0);
});

test('parseVtt: header, notes, settings, hours, CRLF, partial', () => {
  const v = 'WEBVTT\n\nNOTE x\n\n1\n00:00:01.000 --> 00:00:02.500 align:start\nHello\n<i>there</i>\n\n' +
    '01:00:05.250 --> 01:00:06.000\nLate\r\n\r\n00:10.000 --> 00:11.000\nShort form\n\n' +
    '00:00:03.000 --> 00:00:03.000\nzero\n\n00:00:04.000 --> 00:00:05.000\n\n';
  assert.deepEqual(parseVtt(v), [
    { start: 1, end: 2.5, text: 'Hello\n<i>there</i>' },
    { start: 3605.25, end: 3606, text: 'Late' },
    { start: 10, end: 11, text: 'Short form' },
  ]);
  assert.deepEqual(parseVtt(''), []);
  assert.deepEqual(parseVtt('WEBVTT\n\n'), []);
});
