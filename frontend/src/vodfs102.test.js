// node --test frontend/src/vodfs102.test.js : dev102 VOD full screen (web). Zapp's controls live in the stage, so full
// screen must always end on the stage: the browser's own Full Screen of the bare <video> (Firefox right-click >
// Full Screen, native controls' button) moves to the stage, our exit leaves fully (no stop on the bare video), the
// mouse wake stays one light handler, TV untouched.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fsAct } from './vodfs.js';

const read = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');
const vp = read('./VodPlayer.svelte');
const stage = { n: 'stage' };
const video = { n: 'video' };

test('fsAct: stage or none = reset, bare video = move to stage, our exit popped onto it = exit', () => {
  assert.equal(fsAct(null, stage, video, false), 'reset');
  assert.equal(fsAct(null, stage, video, true), 'reset');
  assert.equal(fsAct(stage, stage, video, false), 'reset');
  assert.equal(fsAct(stage, stage, video, true), 'reset');
  assert.equal(fsAct(video, stage, video, false), 'stage');
  assert.equal(fsAct(video, stage, video, true), 'exit');
  assert.equal(fsAct({ n: 'other' }, stage, video, false), 'none'); // live stage, trailer: not ours
  assert.equal(fsAct(undefined, stage, video, false), 'reset');
});

test('VodPlayer: full screen is the stage, exit flags leaving, one fullscreenchange listener (web only)', () => {
  assert.match(vp, /import \{ fsAct \} from '\.\/vodfs\.js'/);
  assert.match(vp, /const fullscreen = \(\) => \(document\.fullscreenElement \? exitFs\(\) : stageEl\?\.requestFullscreen\?\.\(\)\.catch\(\(\) => \{\}\)\);/);
  assert.match(vp, /function exitFs\(\) \{\s*if \(!document\.fullscreenElement\) return;\s*leaving = true;\s*document\.exitFullscreen/);
  assert.doesNotMatch(vp, /video\.parentElement\.requestFullscreen/);
  // collapse (Esc / Collapse button) uses the same full exit
  assert.match(vp, /function collapse\(\) \{\s*exitFs\(\);/);
  const fx = vp.slice(vp.indexOf('const a = fsAct('));
  assert.match(vp, /\$effect\(\(\) => \{\s*if \(TV\) return;\s*const on = \(\) => \{\s*const a = fsAct\(document\.fullscreenElement, stageEl, video, leaving\);/);
  assert.match(fx, /a === 'exit'\) document\.exitFullscreen/);
  assert.match(fx, /a === 'stage'\) stageEl\?\.requestFullscreen\?\.\(\)\.catch\(\(\) => video && \(video\.controls = true\)\)/);
  assert.match(fx, /if \(video\?\.controls\) video\.controls = false;/);
  assert.match(fx, /document\.addEventListener\('fullscreenchange', on\);\s*return \(\) => document\.removeEventListener\('fullscreenchange', on\);/);
  assert.equal((vp.match(/addEventListener\('fullscreenchange'/g) || []).length, 1);
});

test('VodPlayer: mouse wake stays one light handler on the player root, controls hidden by the idle class', () => {
  assert.match(vp, /onpointermove=\{full \? wake : undefined\}/);
  assert.match(vp, /function wake\(\) \{\s*idle = false;\s*clearTimeout\(idleT\);\s*idleT = setTimeout\(/);
  assert.match(vp, /class:idle=\{full && idle\}/);
  assert.match(vp, /\.idle \.top,\s*\.idle \.bar \{\s*opacity: 0;/);
  // the stage holds the controls (top bar + seek bar) so a full-screen stage shows them
  const st = vp.indexOf('class="stage"');
  assert.ok(st > 0 && vp.indexOf('<div class="top">', st) > st && vp.indexOf('<div class="bar"', st) > st);
  // no native controls attribute in the markup (only the stand-in above, set at run time)
  const tag = vp.slice(vp.indexOf('<video\n'), vp.indexOf('></video>'));
  assert.match(tag, /bind:this=\{vel\}/); // dev119: video = vel or the native facade
  assert.doesNotMatch(tag, /\scontrols[\s=>]/);
});
