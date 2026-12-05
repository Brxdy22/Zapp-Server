// node --test frontend/src/slowsrc131.test.js (dev131: the server moves a slow Auto source; the player re-sources)
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { kindOf } from './vodretry.js';

const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');
const VP = src('./VodPlayer.svelte');

test('409 moved: hls.js and the native player re-source (never a hard error)', () => {
  assert.match(VP, /d\.response\?\.code === 409\) return srcMoved\(\)/);
  assert.match(VP, /h === 409\) return srcMoved\(\)/);
  assert.equal(kindOf({ status: 409 }), 'hard'); // why 409 must be caught before fail()
});

test('srcMoved: note, same spot (reSource), never for a recording or a pick in progress', () => {
  const fn = VP.slice(VP.indexOf('function srcMoved()'), VP.indexOf('// A pick on the title page'));
  assert.match(fn, /if \(switching \|\| rec\) return;/);
  assert.match(fn, /showNote\(tt\('providers\.faster'\)\)/);
  assert.match(fn, /reSource\(\);/);
});

test('direct play: a network failure asks which source plays (Auto only) before retrying', () => {
  const fn = VP.slice(VP.indexOf('async function fail('), VP.indexOf('const jsonOf'));
  assert.match(fn, /kind === 'net' && used === 'direct' && !rec/);
  assert.match(fn, /st\.pick == null && st\.current != null && st\.current !== info\.acct\) return srcMoved\(\)/);
});

test('en: the note text', () => {
  assert.equal(JSON.parse(src('./locales/en.json')).providers.faster, 'Switched to a faster source');
});
