// node --test frontend/src/vodkeys.test.js
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { mediaAction, seekDir, holdDist, holdTarget } from './vodkeys.js';

const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');

test('media keys map to one action, by key name or by keyCode when the key is unknown', () => {
  assert.equal(mediaAction({ key: 'MediaPlayPause' }), 'toggle');
  assert.equal(mediaAction({ key: 'MediaPlay' }), 'play');
  assert.equal(mediaAction({ key: 'MediaPause' }), 'pause');
  assert.equal(mediaAction({ key: 'MediaFastForward' }), 'fwd');
  assert.equal(mediaAction({ key: 'MediaRewind' }), 'back');
  assert.equal(mediaAction({ key: 'MediaTrackNext' }), 'next');
  assert.equal(mediaAction({ key: 'Unidentified', keyCode: 179 }), 'toggle');
  assert.equal(mediaAction({ key: '', keyCode: 228 }), 'fwd');
  assert.equal(mediaAction({ key: 'Unidentified', keyCode: 227 }), 'back');
  assert.equal(mediaAction({ key: 'Unidentified', keyCode: 176 }), 'next');
});

test('normal keys are not media keys (a real key name wins over a keyCode)', () => {
  for (const key of ['Enter', 'ArrowLeft', 'Escape', ' ', 'k', 'MediaTrackPrevious', 'ChannelUp']) assert.equal(mediaAction({ key, keyCode: 179 }), null);
  assert.equal(mediaAction(null), null);
  assert.equal(mediaAction({}), null);
});

test('seek direction: Left / Rewind back, Right / FastForward forward, others none', () => {
  assert.equal(seekDir({ key: 'ArrowLeft' }), -1);
  assert.equal(seekDir({ key: 'MediaRewind' }), -1);
  assert.equal(seekDir({ key: 'ArrowRight' }), 1);
  assert.equal(seekDir({ key: 'MediaFastForward' }), 1);
  for (const key of ['ArrowUp', 'ArrowDown', 'Enter', 'MediaPlayPause']) assert.equal(seekDir({ key }), 0);
});

test('hold speeds up: 20 s/s, then 60 s/s after 2 s, then 150 s/s after 5 s', () => {
  assert.equal(holdDist(0), 0);
  assert.equal(holdDist(-50), 0);
  assert.equal(holdDist(1000), 20);
  assert.equal(holdDist(2000), 40);
  assert.equal(holdDist(3000), 100);
  assert.equal(holdDist(5000), 220);
  assert.equal(holdDist(6000), 370);
  // speed never drops
  let last = 0;
  for (let ms = 0; ms <= 12000; ms += 250) {
    const d = holdDist(ms);
    assert.ok(d >= last);
    last = d;
  }
});

test('hold target is clamped to the title (start, end - 1) and works without a duration', () => {
  assert.equal(holdTarget(100, 1, 1000, 3600), 120);
  assert.equal(holdTarget(100, -1, 1000, 3600), 80);
  assert.equal(holdTarget(10, -1, 5000, 3600), 0);
  assert.equal(holdTarget(3500, 1, 5000, 3600), 3599);
  assert.equal(holdTarget(100, 1, 1000, NaN), 120);
  assert.equal(holdTarget(100, 1, 1000, Infinity), 120);
});

test('VodPlayer wiring: media keys first, OK toggles with the controls hidden, hold seeks once on key up', () => {
  const s = src('./VodPlayer.svelte');
  const tv = s.slice(s.indexOf('function tvKey('), s.indexOf('// TV: the full page player takes focus'));
  assert.ok(tv.indexOf('mediaAction(e)') < tv.indexOf('if (!full)'), 'media keys work in the mini player too');
  assert.match(tv, /k === 'Enter'\) return \(e\.repeat \|\| toggle\(\), true\)/);
  assert.match(tv, /seekDir\(e\)[\s\S]*holdKey\(e, dir\)/);
  assert.ok(tv.indexOf("k === 'Escape'") < tv.indexOf('seekDir(e)'), 'Back keeps its job before seek / OK');
  assert.match(s, /addEventListener\('keyup', keyUp\)/);
  assert.match(s, /removeEventListener\('keyup', keyUp\)/);
  assert.match(s, /removeEventListener\('keyup', keyUp\);\s*\n\s*clearTimeout\(holdT\)/);
  // no per-frame work for the hold: no rAF, no interval
  const hk = s.slice(s.indexOf('function holdKey('), s.indexOf('function tvKey('));
  assert.doesNotMatch(hk, /requestAnimationFrame|setInterval/);
  assert.match(hk, /if \(a === 'next'\)[^\n]*goNext\(\)/);
});

test('live Player: media Play / Pause toggles, FF / Rew used up, pick mode keeps the key', () => {
  const s = src('./Player.svelte');
  const tv = s.slice(s.indexOf('function tvKey('), s.indexOf('// TV: the docked / side tile'));
  assert.match(tv, /MV\.pick \? null : mediaAction\(e\)/);
  assert.match(tv, /togglePlay\(\)/);
  assert.match(tv, /if \(ma\) return true;/);
  assert.ok(tv.indexOf('CH[k]') < tv.indexOf('mediaAction(e)'), 'Next / Previous still zap');
});
