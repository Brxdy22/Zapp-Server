// node --test frontend/src/dvr99.test.js : dev99 DVR playback: which recordings play, the player route, the
// VOD player's recording kind (base, resume route, no sources, live edge), the router entry (kids too).
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { recPlayable, recHash, REC_DONE } from './dvrcore.js';

const read = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');
const it = { id: 6, ch: 7, title: 'Show', sub: 'Part 1', start: 1, end: 2, status: 'completed', play: true };

test('playable: in progress, finished with a file; never scheduled / failed / empty', () => {
  assert.equal(recPlayable({ ...it, status: 'recording' }), true);
  for (const s of REC_DONE) assert.equal(recPlayable({ ...it, status: s }), true, s);
  assert.equal(recPlayable({ ...it, status: 'stopped', play: false }), false); // stopped before the first segment
  for (const s of ['scheduled', 'failed', 'unknown']) assert.equal(recPlayable({ ...it, status: s }), false, s);
  assert.equal(recPlayable(null), false);
  assert.equal(recHash('12'), '#/vod/rec/12/play');
});

test('playRec seeds the name and opens the rec player route', () => {
  const s = read('./dvr.svelte.js');
  assert.match(s, /export function playRec\(item, fromStart = false\)/);
  assert.match(s, /playVod\('rec', item\.id, fromStart\)/);
  assert.match(s, /seed\.set\(`rec:\$\{item\.id\}`/);
});

test('VodPlayer: recording kind uses /api/dvr/<id>, its own resume route, no source picker, live edge', () => {
  const s = read('./VodPlayer.svelte');
  assert.match(s, /const base = rec \? `\/api\/dvr\/\$\{id\}`/);
  assert.match(s, /const to = rec \? `\$\{base\}\/resume` : '\/api\/vod\/resume'/);
  assert.match(s, /srcOn = !rec/);
  assert.match(s, /if \(rec\) return fail\('busy'\)/); // no source fallback for a recording
  assert.match(s, /use === 'live' \? 0 : -1/); // in progress starts at its start, not the live edge
  assert.match(s, /hls\?\.liveSyncPosition/);
  assert.match(s, /if \(rec\) \(info = null\)/); // a retry asks /info again (in progress may have finished)
  assert.match(s, /location\.replace\(rec \? '#\/recordings'/);
});

test('router: #/vod/rec/<id>/play plays (no title page), kid profiles reach it (server gates kid OK)', () => {
  const a = read('./App.svelte');
  const r = read('./approute.js'); // route parsing / kid guard live in approute.js
  assert.match(r, /\['movie', 'person', 'series', 'episode', 'rec'\]/);
  assert.match(r, /arg === 'episode' \|\| arg === 'rec' \|\|/);
  assert.match(a, /route\.kind !== 'episode' && route\.kind !== 'rec'/);
  assert.match(r, /r\.page === 'vod' && r\.kind === 'rec'/);
});

test('strings: refusal reasons and live button exist', () => {
  const en = JSON.parse(read('./locales/en.json'));
  for (const k of ['notyet', 'failed', 'nofile', 'gone', 'kids']) assert.ok(en.vod.rec.err[k], k);
  assert.ok(en.vod.rec.live && en.vod.rec.liveKey && en.app.h1.recording);
});
