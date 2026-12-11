import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { gate, ready, manualOk, okId, lookOk } from './trgate.js';
import { embedUrl, level, parse, cmd, LISTEN, blocked, SOUND_WAIT, YT, autoResume } from './trailer.js';
import { idleClock, idleAct, idleTick, hush, IDLE_MS, THROTTLE_MS, FIRST_MS } from './trailer.js';

const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');
const ID = 'dQw4w9WgXcQ';
const base = { id: ID, on: true, kid: false, reduced: false, saveData: false, vod: false, live: false, hidden: false, stopped: false };

test('okId: 11-char YouTube ids only', () => {
  assert.equal(okId(ID), true);
  for (const x of ['', 'short', ID + 'x', 'dQw4w9WgXc!', null, 5, undefined]) assert.equal(okId(x), false);
});

test('gate: every condition blocks autoplay', () => {
  assert.equal(gate(base), true);
  for (const [k, v] of [['id', ''], ['on', false], ['kid', true], ['saveData', true], ['vod', true], ['live', true], ['hidden', true], ['stopped', true]])
    assert.equal(gate({ ...base, [k]: v }), false, k);
  assert.equal(gate(null), false);
});

test('manualOk: Trailer button ignores the setting and reduced motion, never kids or over a playing title', () => {
  assert.equal(manualOk({ ...base, on: false, reduced: true, stopped: true }), true);
  for (const k of ['kid', 'vod', 'hidden']) assert.equal(manualOk({ ...base, [k]: true }), false, k);
  assert.equal(manualOk({ ...base, live: true }), true, 'dev137: live playing keeps the button (press pauses live)');
  assert.equal(manualOk({ ...base, id: 'x' }), false);
});

test('embedUrl: nocookie host, no controls, loop, JS API with origin, sound or muted', () => {
  const u = new URL(embedUrl(ID, 'https://zapp.example', false));
  assert.equal(u.origin, YT);
  assert.equal(u.pathname, `/embed/${ID}`);
  const q = Object.fromEntries(u.searchParams);
  assert.equal(q.autoplay, '1');
  assert.equal(q.mute, '0');
  assert.equal(q.controls, '0');
  assert.equal(q.disablekb, '1');
  assert.equal(q.fs, '0');
  assert.equal(q.loop, '1');
  assert.equal(q.playlist, ID);
  assert.equal(q.enablejsapi, '1');
  assert.equal(q.origin, 'https://zapp.example');
  assert.equal(new URL(embedUrl(ID, 'https://z', true)).searchParams.get('mute'), '1');
});

test('level: saved web level, never full; TV 100', () => {
  assert.deepEqual(level(false, { volume: 0.3, muted: false }), { vol: 30, muted: false });
  assert.deepEqual(level(false, { volume: 0.3, muted: true }), { vol: 30, muted: true });
  assert.deepEqual(level(false, null), { vol: 50, muted: false }); // nothing saved: half, like the players
  assert.deepEqual(level(false, { volume: 'x' }), { vol: 50, muted: false });
  assert.deepEqual(level(false, { volume: 7 }), { vol: 100, muted: false }); // clamped junk
  assert.deepEqual(level(false, { volume: 0 }), { vol: 1, muted: true });
  assert.deepEqual(level(true, { volume: 0.2, muted: true }), { vol: 100, muted: false });
});

test('parse: YouTube widget messages, junk ignored', () => {
  assert.deepEqual(parse('{"event":"onReady","id":1}'), { ev: 'ready' });
  assert.deepEqual(parse('{"event":"onStateChange","info":1}'), { ev: 'state', v: 1 });
  assert.deepEqual(parse('{"event":"infoDelivery","info":{"playerState":2,"currentTime":3}}'), { ev: 'state', v: 2 });
  assert.equal(parse('{"event":"infoDelivery","info":{"currentTime":3}}'), null);
  assert.deepEqual(parse({ event: 'onError', info: 150 }), { ev: 'error', v: 150 });
  for (const x of ['', 'x', '{bad', null, 5, '[1]', '{"event":"other"}', '{' + 'x'.repeat(30000)]) assert.equal(parse(x), null);
});

test('cmd / LISTEN: widget command JSON', () => {
  assert.deepEqual(JSON.parse(cmd('setVolume', [30])), { event: 'command', func: 'setVolume', args: [30], id: 1, channel: 'widget' });
  assert.deepEqual(JSON.parse(cmd('mute')).args, []);
  assert.equal(JSON.parse(LISTEN).event, 'listening');
});

test('blocked: browser refused sound -> muted fallback', () => {
  const st = { muted: false, ours: false, played: false, ready: true, state: -1, waited: SOUND_WAIT };
  assert.equal(blocked(st), true); // still unstarted after the wait
  assert.equal(blocked({ ...st, state: 5 }), true); // cued
  assert.equal(blocked({ ...st, state: 2, waited: 0 }), true); // paused by the browser at once
  assert.equal(blocked({ ...st, waited: SOUND_WAIT - 1 }), false);
  assert.equal(blocked({ ...st, state: 3 }), false); // buffering: wait
  assert.equal(blocked({ ...st, state: 1 }), false);
  assert.equal(blocked({ ...st, muted: true }), false); // already muted
  assert.equal(blocked({ ...st, ours: true, state: 2 }), false); // we paused it (out of view)
  assert.equal(blocked({ ...st, played: true, state: 2 }), false); // played with sound before
  assert.equal(blocked({ ...st, ready: false }), false);
});

test('Trailer.svelte: inert layer, safe iframe, never writes zapp.volume', () => {
  const s = src('./Trailer.svelte');
  assert.match(s, /class="tr"[^>]*inert aria-hidden="true"/);
  assert.match(s, /sandbox="allow-scripts allow-same-origin"/);
  assert.match(s, /referrerpolicy="strict-origin-when-cross-origin"/);
  assert.match(s, /tabindex="-1"/);
  assert.match(s, /pointer-events: none/);
  assert.doesNotMatch(s, /setItem/);
  assert.match(s, /e\.origin !== YT/);
});

test('Title.svelte: trailer chunk lazy, Play stops it, kid + settings gate', () => {
  const s = src('./Title.svelte');
  assert.match(s, /\{#await import\('\.\/Trailer\.svelte'\)/);
  assert.doesNotMatch(s, /from '\.\/trailer\.js'/); // only the tiny gate in the Title chunk
  assert.match(s, /function playMain[^}]*trStop = true/);
  assert.match(s, /kid: !!kidOf\(\)/);
  assert.match(s, /on: TV \? ST\.trailersTv : ST\.trailers/); // dev84: TV opt-in
});

test('ready (dev83): autoplay state without the id', () => {
  const { id, ...env } = base;
  assert.equal(ready(env), true);
  for (const k of ['kid', 'saveData', 'vod', 'live', 'hidden', 'stopped']) assert.equal(ready({ ...env, [k]: true }), false, k);
  assert.equal(ready({ ...env, on: false }), false);
  assert.equal(gate({ ...env, id: 'x' }), false); // still needs an id to play
});

test('Title.svelte (dev83): fallback asks once per title, only with TMDB data and no stored id', () => {
  const s = src('./Title.svelte');
  assert.match(s, /if \(trId \|\| !d\?\.tmdb \|\| !d\.tmdb_id \|\| trFound\.has\(ck\) \|\| !lookOk\(trEnv\)\) return;/);
  assert.match(s, /\/api\/vod\/trailer\?kind=/);
  assert.match(s, /whenIdle\(\(\) => trLook\(\)/); // dev135: one lookup helper (auto + button)
});

test('TV (dev84): opt-in button, inert iframe skipped by the D-pad, visible ring on the Unmute button', () => {
  const s = src('./Title.svelte');
  assert.match(s, /trCan = \$derived\(!trBad && \(!TV \|\| ST\.trailersTv\) && manualOk/);
  assert.doesNotMatch(s, /!TV && !trBad/);
  const nav = src('./tvnav.js');
  assert.match(nav, /!el\.closest\('\[inert\], \[aria-hidden="true"\]'\)/); // tvnav skips the iframe layer
  assert.match(src('./tv.css'), /html\.tv \.trmute\.hot:focus-visible/);
  assert.doesNotMatch(src('./Trailer.svelte'), /data-nav-first|autofocus/); // never the default focus
});

test('blocked / autoResume (dev87): a user pause is never "sound blocked" and never auto-resumed', () => {
  const st = { muted: false, ours: false, user: true, played: false, state: 2, ready: true, waited: 9999 };
  assert.equal(blocked(st), false);
  assert.equal(blocked({ ...st, user: false }), true);
  assert.equal(autoResume({ ours: true, user: false }), true); // we paused it out of view: back in view plays
  assert.equal(autoResume({ ours: true, user: true }), false); // the user paused: stays paused
  assert.equal(autoResume({ ours: false, user: false }), false);
  assert.equal(autoResume(null), false);
});

test('idle clock (dev87): idle after IDLE_MS, activity throttled while awake, always wakes when idle', () => {
  const c = idleClock(1000);
  assert.equal(c.idle, false);
  assert.equal(idleTick(c, 1000 + IDLE_MS - 500), 500); // check again in 500 ms
  assert.equal(idleAct(c, 1000 + THROTTLE_MS - 1), false); // throttled: the clock is not reset
  assert.equal(c.last, 1000);
  assert.equal(idleAct(c, 3000), true); // counted: restarts the wait
  assert.equal(idleTick(c, 1000 + IDLE_MS), 2000); // the old deadline passed, the new one not yet
  assert.equal(c.idle, false);
  assert.equal(idleTick(c, 3000 + IDLE_MS), 0);
  assert.equal(c.idle, true);
  assert.equal(idleAct(c, 3000 + IDLE_MS + 1), true); // idle: even an instant move wakes it
  assert.equal(c.idle, false);
});

test('hush (dev87): hide only while playing + idle, never on hover or focus on a hidden detail', () => {
  const s = { playing: true, idle: true, hover: false, hold: false };
  assert.equal(hush(s), true);
  for (const [k, v] of [['playing', false], ['idle', false], ['hover', true], ['hold', true]])
    assert.equal(hush({ ...s, [k]: v }), false, k);
  assert.equal(hush(null), false);
});

test('Trailer.svelte (dev87): Pause button, user pause kept, hide listeners only while playing and removed', () => {
  const s = src('./Trailer.svelte');
  // the name says what OK does next (the TV focus label reads it): Pause trailer / Play trailer
  assert.match(s, /class="trbtn trpause"[\s\S]*?aria-label=\{t\(paused \? 'title\.trailerPlayTip' : 'title\.trailerPauseTip'\)\}/);
  assert.match(s, /if \(!on \|\| paused \|\| !onhush\) return;/);
  for (const ev of ['pointermove', 'pointerdown', 'focusin', 'focusout', 'scroll', 'keydown']) {
    assert.match(s, new RegExp(`addEventListener\\('${ev}'`), ev);
    assert.match(s, new RegExp(`removeEventListener\\('${ev}'`), ev);
  }
  assert.doesNotMatch(s, /requestAnimationFrame/); // no per-frame work
  const T = src('./Title.svelte');
  assert.match(T, /class:hush=\{trHush && trShow\}/);
  assert.match(T, /\.hero\.hush \.info,\s*\.hero\.hush \.poster \{/); // dev94: buttons row is outside .info, never hides
  assert.match(T, /prefers-reduced-motion: reduce/);
  const en = JSON.parse(src('./locales/en.json'));
  assert.ok(en.title.trailerPauseTip && en.title.trailerPlayTip);
});

test('dev89: reduced motion no longer blocks autoplay (the Trailers setting decides)', () => {
  assert.equal(gate({ ...base, reduced: true }), true);
  assert.doesNotMatch(src('./Title.svelte'), /matchMedia\('\(prefers-reduced-motion/);
});

test('lookOk (dev89): TMDB lookup whenever trailers are on, not only when autoplay would run now', () => {
  const { id, ...env } = base;
  for (const k of ['vod', 'live', 'stopped', 'reduced']) assert.equal(lookOk({ ...env, [k]: true }), true, k);
  for (const k of ['kid', 'saveData', 'hidden']) assert.equal(lookOk({ ...env, [k]: true }), false, k);
  assert.equal(lookOk({ ...env, on: false }), false); // trailers off: zero cost
  assert.equal(lookOk(null), false);
});

test('Title.svelte (dev89): movies and series share one trailer path', () => {
  const s = src('./Title.svelte');
  assert.match(s, /\/api\/vod\/trailer\?kind=\$\{series \? 'series' : 'movie'\}&tmdb=\$\{d\.tmdb_id\}/);
  assert.match(s, /const trId = \$derived\(d\?\.trailer \|\| trFb\)/); // stored id for both kinds
  assert.doesNotMatch(s, /trAuto = \$derived\([^)]*series/); // autoplay gate has no kind condition
  assert.doesNotMatch(s, /trCan = \$derived\([^)]*series/);
  // a live tile counts only while it really plays; a failed backdrop does not hold the trailer back
  assert.match(s, /const liveOn = \$derived\(!LP\.off && !LP\.paused && !!LP\.ch && !LT_\[LP\.active\]\?\.error\);/);
  assert.match(s, /onerror=\{\(\) => \(bgBad = true\)\}/);
  assert.match(s, /!\(bgOn \|\| bgBad \|\| !d\?\.backdrop\)/);
});

test('player (dev89): an emptied live element updates P.paused (load() fires no pause event)', () => {
  const s = src('./player.svelte.js');
  assert.match(s, /addEventListener\('emptied', \(\) => \{\s*if \(r\.nv\) return;[^\n]*\s*unstall\(\);[^}]*if \(i === P\.active\) P\.paused = el\.paused;/);
});
