// node --test frontend/src/subs54.test.js
// dev54 subtitle rules: VOD forced-track default (pickForced / startSub), live captions off by default
// (livesubs.js, liveTrack).
import test from 'node:test';
import assert from 'node:assert/strict';
import { isForced, pickForced, startSub, liveTrack } from './tracks.js';
import { liveSubOf, liveCc, setLiveSub, endLiveSub } from './livesubs.js';

const full = (lang, i) => ({ i, lang, title: '', forced: false });
const forced = (lang, i, title = '') => ({ i, lang, title, forced: true });

test('isForced: disposition flag or a forced-style title', () => {
  assert.ok(isForced({ forced: true }));
  assert.ok(isForced({ title: 'English (Forced)' }));
  assert.ok(isForced({ title: 'Foreign parts only' }));
  assert.ok(isForced({ title: 'foreign dialogue' }));
  assert.ok(isForced({ title: 'Parts only' }));
  assert.ok(!isForced({ title: 'English SDH' }));
  assert.ok(!isForced({ title: 'Reinforced concrete' })); // word boundary
  assert.ok(!isForced(null));
});

test('pickForced: UI language first, then audio language, then an untagged forced track', () => {
  const subs = [full('eng', 0), forced('ger', 1), forced('eng', 2)];
  assert.equal(pickForced(subs, 'ger', 'en'), 2); // UI English wins
  assert.equal(pickForced(subs, 'ger', 'fr'), 1); // no French forced: the audio language
  assert.equal(pickForced([forced('und', 0)], 'eng', 'en'), 0); // untagged
  assert.equal(pickForced([forced('spa', 0)], 'eng', 'en'), -1); // other language only: none
  assert.equal(pickForced([full('eng', 0), full('spa', 1)], 'eng', 'en'), -1); // no forced track: off
  assert.equal(pickForced([], 'eng', 'en'), -1);
  assert.equal(pickForced([{ i: 0, lang: 'eng', title: 'English Forced' }], '', 'en'), 0); // title-only flag
});

test('pickForced: original English audio + forced English is still on (shows only the foreign scenes)', () => {
  assert.equal(pickForced([full('eng', 0), forced('eng', 1)], 'eng', 'en'), 1);
});

test('startSub: no forced track and no pref = off', () => {
  assert.equal(startSub([full('eng', 0), full('fre', 1)], { pref: '', audioLang: 'eng', uiLang: 'en' }), -1);
  assert.equal(startSub([], { pref: 'en' }), -1);
});

test('startSub: forced default when nothing else asked for', () => {
  const subs = [full('eng', 0), forced('eng', 1)];
  assert.equal(startSub(subs, { pref: '', audioLang: 'eng', uiLang: 'en' }), 1);
});

test('startSub: Settings pref (a full track) beats the forced default', () => {
  const subs = [forced('eng', 0), full('eng', 1), full('spa', 2)];
  assert.equal(startSub(subs, { pref: 'es', audioLang: 'eng', uiLang: 'en' }), 2);
  assert.equal(startSub(subs, { pref: 'en', audioLang: 'eng', uiLang: 'en' }), 1);
  // pref language missing: forced default still applies
  assert.equal(startSub(subs, { pref: 'de', audioLang: 'eng', uiLang: 'en' }), 0);
});

test('startSub: the viewer pick for the title wins (off, or a track, also on another source)', () => {
  const subs = [full('eng', 0), forced('eng', 1)];
  assert.equal(startSub(subs, { pref: 'en', audioLang: 'eng', uiLang: 'en', manual: 'off' }), -1);
  assert.equal(startSub(subs, { pref: '', audioLang: 'eng', uiLang: 'en', manual: { lang: 'eng', forced: false, title: '', i: 0 } }), 0);
  // other source: stream numbers differ, same language + kind
  const other = [forced('eng', 4), full('eng', 7)];
  assert.equal(startSub(other, { manual: { lang: 'eng', forced: false, title: '', i: 0 } }), 1);
  // picked track not in this source: normal start rules
  assert.equal(startSub(other, { uiLang: 'en', manual: { lang: 'jpn', forced: false, title: '', i: 2 } }), 0);
});

test('live: subtitles off on every channel start; a pick holds for the channel session only', () => {
  const m = new Map();
  assert.equal(liveSubOf(7, m), -1);
  assert.equal(liveCc(7, m), false);
  setLiveSub(7, 'on', m);
  assert.equal(liveSubOf(7, m), 'on');
  assert.equal(liveCc(7, m), true);
  assert.equal(liveSubOf(8, m), -1); // other channel: off
  setLiveSub(7, 1, m);
  assert.equal(liveSubOf(7, m), 1);
  endLiveSub(7, m); // zap away / stop
  assert.equal(liveSubOf(7, m), -1);
  setLiveSub(9, 0, m);
  setLiveSub(9, -1, m); // turned off again
  assert.equal(liveCc(9, m), false);
  assert.equal(liveSubOf(null, m), -1);
});

test('liveTrack: off by default even when the stream carries captions; on = pref language or first', () => {
  const langs = ['en', 'es'];
  assert.equal(liveTrack(langs, -1, 'en'), -1); // Settings pref does not turn live captions on
  assert.equal(liveTrack(langs, undefined, 'on'), -1);
  assert.equal(liveTrack(langs, 'on', 'es'), 1);
  assert.equal(liveTrack(langs, 'on', ''), 0);
  assert.equal(liveTrack(langs, 'on', 'de'), 0);
  assert.equal(liveTrack([], 'on', ''), -1);
  assert.equal(liveTrack(langs, 1), 1);
  assert.equal(liveTrack(langs, 5), -1);
});
