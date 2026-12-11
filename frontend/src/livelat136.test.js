// dev136: music / audio-only live channels default to the 'safe' live delay (provider silences of 10-15 s);
// a picked delay wins, other channels unchanged, no restart and no start delay.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { latKey, latFor, codecsAudioOnly, levelsAudioOnly } from './livelat.js';

const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');
const LAT = { low: { sync: 8, max: 14 }, normal: { sync: 12, max: 20 }, safe: { sync: 18, max: 30 } };

test('latKey: default + audio-only -> safe; a pick always wins; video channels as set', () => {
  assert.equal(latKey('normal', false, true), 'safe');
  assert.equal(latKey('normal', false, false), 'normal');
  assert.equal(latKey('normal', true, true), 'normal'); // default picked on purpose
  assert.equal(latKey('low', true, true), 'low');
  assert.equal(latKey('low', true, false), 'low');
  assert.equal(latKey('safe', true, false), 'safe');
});

test('latFor: table entries, same object for the same key, unknown -> normal', () => {
  assert.deepEqual(latFor(LAT, 'normal', false, true), { sync: 18, max: 30 });
  assert.equal(latFor(LAT, 'normal', false, false), LAT.normal);
  assert.equal(latFor(LAT, 'normal', true, true), latFor(LAT, 'normal', false, false));
  assert.equal(latFor(LAT, 'bogus', true, false), LAT.normal);
});

test('codecsAudioOnly: only an audio track counts', () => {
  assert.equal(codecsAudioOnly({ audio: { codec: 'mp4a.40.2' } }), true);
  assert.equal(codecsAudioOnly({ audio: {}, video: {} }), false);
  assert.equal(codecsAudioOnly({ video: {} }), false);
  assert.equal(codecsAudioOnly({ audiovideo: {} }), false);
  assert.equal(codecsAudioOnly({ audio: {}, audiovideo: {} }), false);
  assert.equal(codecsAudioOnly(null), false);
  assert.equal(codecsAudioOnly(undefined), false);
});

test('levelsAudioOnly: every level audio codec only; no CODECS -> unknown (false)', () => {
  assert.equal(levelsAudioOnly([{ audioCodec: 'mp4a.40.2' }]), true);
  assert.equal(levelsAudioOnly([{ audioCodec: 'mp4a.40.2' }, { audioCodec: 'mp4a.40.5' }]), true);
  assert.equal(levelsAudioOnly([{ audioCodec: 'mp4a.40.2', videoCodec: 'avc1.64001f' }]), false);
  assert.equal(levelsAudioOnly([{ audioCodec: 'mp4a.40.2', width: 1280, height: 720 }]), false);
  assert.equal(levelsAudioOnly([{ audioCodec: 'mp4a.40.2' }, { audioCodec: 'mp4a.40.2', videoCodec: 'avc1' }]), false);
  assert.equal(levelsAudioOnly([{}]), false); // Zapp's own playlists: no CODECS
  assert.equal(levelsAudioOnly([]), false);
  assert.equal(levelsAudioOnly(null), false);
});

test('settings: a pick is remembered even when equal to the default; server saved choice counts', () => {
  const s = src('./settings.svelte.js');
  assert.match(s, /const PICKED = 'zapp\.picked';/);
  assert.match(s, /export const isPicked = \(k\) => picked\.has\(k\) \|\| S\[k\] !== DEFAULTS\[k\];/);
  assert.match(s, /if \(!OK\[k\]\?\.\(v\)\) return;\n\s*markPicked\(k\);\n\s*if \(S\[k\] === v\) return;/);
  assert.match(s, /if \(saved\.has\(k\) && S\[k\] === srv\[k\]\) markPicked\(k\);/);
  assert.match(s, /export const LATENCY = \{ low: \{ sync: 8, max: 14 \}, normal: \{ sync: 12, max: 20 \}, safe: \{ sync: 18, max: 30 \} \};/);
});

test('player: per-start delay, audio-only known channels start at safe, late detection moves targets only', () => {
  const p = src('./player.svelte.js');
  assert.match(p, /const latOf = \(id\) => latFor\(LATENCY, S\.liveLatency, isPicked\('liveLatency'\), AUD\.has\(id\)\);/);
  assert.match(p, /r\.lat = latOf\(ch\.id\);\n\s*if \(Hls\.isSupported\(\)\) \{/);
  assert.match(p, /liveSyncDuration: sync,\n\s*liveMaxLatencyDuration: r\.lat\.max,/);
  assert.match(p, /maxLiveSyncPlaybackRate: 1,/); // no speed-up: a bigger target never seeks / races
  // cold start untouched: short first playlist still starts near its end
  assert.match(p, /if \(t < sync\) h\.targetLatency = Math\.max\(2, t\);/);
  assert.match(p, /h\.once\(Hls\.Events\.FRAG_BUFFERED, \(\) => \(\(run = true\), \(h\.targetLatency = r\.lat\.sync\)\)\);/);
  // detection: once per start, from hls.js data already there (no API call, no per-frame work)
  assert.match(p, /h\.once\(Hls\.Events\.BUFFER_CODECS, \(_, d\) => codecsAudioOnly\(d\) && audioOnly\(\)\);/);
  assert.match(p, /levelsAudioOnly\(d\?\.levels\) && audioOnly\(\)/);
  const fn = p.match(/const audioOnly = \(\) => \{[\s\S]*?\n {4}\};/)?.[0] || '';
  assert.match(fn, /if \(h !== r\.hls \|\| AUD\.has\(ch\.id\)\) return;/);
  assert.match(fn, /if \(l === r\.lat\) return;/); // picked delay: nothing changes
  assert.match(fn, /if \(!r\.dvr\) h\.config\.liveMaxLatencyDuration = l\.max;/); // rewound keeps 1e6
  assert.match(fn, /if \(run\) h\.targetLatency = l\.sync;/);
  assert.doesNotMatch(fn, /playIn|loadSource|destroy|fetch/); // no restart, no request
  // seek bar + DVR use the tile's own delay
  assert.match(p, /on \? 1e6 : LIVE_MAX\(r\)/);
  assert.match(p, /end - LIVE_SYNC\(r\)/);
});
