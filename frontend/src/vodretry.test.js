// node --test frontend/src/vodretry.test.js
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createRetry, kindOf, upOf, NET, LAST, BUSY, LOAD, MAX, ROUND_MS, UP_ROUNDS, START_MS } from './vodretry.js';

const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');

test('kindOf sorts failures: transient, busy, load, hard', () => {
  assert.equal(kindOf({ status: 503 }), 'busy');
  assert.equal(kindOf({ status: 429 }), 'load');
  for (const s of [404, 410, 408, 500, 502, 504]) assert.equal(kindOf({ status: s }), 'net', s);
  assert.equal(kindOf({ status: 403 }), 'hard');
  assert.equal(kindOf({ status: 400, net: true }), 'hard');
  assert.equal(kindOf({ net: true }), 'net'); // network drop / timeout, no HTTP code
  assert.equal(kindOf({ code: 2 }), 'net'); // MEDIA_ERR_NETWORK
  assert.equal(kindOf({ code: 4 }), 'hard'); // unsupported at first start: the error (try remux)
  assert.equal(kindOf({ code: 4, started: true }), 'net'); // was playing: the link went away
  assert.equal(kindOf({ code: 3, started: true }), 'hard'); // decode
  assert.equal(kindOf(), 'hard');
});

test('net: same source with backoff, then the next source, then one last try, then the loop', () => {
  const r = createRetry();
  assert.deepEqual(r.next('net'), { act: 'retry', delay: NET[0] });
  assert.deepEqual(r.next('net'), { act: 'retry', delay: NET[1] });
  assert.deepEqual(r.next('net'), { act: 'source' });
  assert.deepEqual(r.next('nosrc'), { act: 'retry', delay: LAST });
  assert.deepEqual(r.next('net'), { act: 'source' });
  assert.deepEqual(r.next('nosrc'), { act: 'round', delay: ROUND_MS, n: 1 }); // never an error
  assert.ok(r.looping);
  assert.ok(NET[0] < NET[1] && NET[1] < LAST && LAST < ROUND_MS);
});

test('moved to another source: it gets its own same-source tries', () => {
  const r = createRetry();
  r.next('net');
  r.next('net');
  assert.equal(r.next('net').act, 'source');
  r.moved();
  assert.deepEqual(r.next('net'), { act: 'retry', delay: NET[0] });
});

test('busy and load: a little later, then the loop (no error)', () => {
  const r = createRetry();
  assert.deepEqual(r.next('busy'), { act: 'retry', delay: BUSY[0] });
  assert.deepEqual(r.next('busy'), { act: 'retry', delay: BUSY[1] });
  assert.equal(r.next('busy').act, 'round');
  const q = createRetry();
  assert.deepEqual(q.next('load'), { act: 'retry', delay: LOAD[0] });
  assert.deepEqual(q.next('load'), { act: 'retry', delay: LOAD[1] });
  assert.equal(q.next('load').act, 'round');
});

test('hard errors never retry, not even in the loop', () => {
  const r = createRetry();
  assert.deepEqual(r.next('hard'), { act: 'fail' });
  assert.deepEqual(r.next('what'), { act: 'fail' });
  assert.equal(r.tries, 0);
  r.next('busy'), r.next('busy'), r.next('busy');
  assert.ok(r.looping);
  assert.deepEqual(r.next('hard'), { act: 'fail' });
});

test('loop: past MAX quick tries, every source once per round, rounds every ROUND_MS forever', () => {
  const r = createRetry();
  let quick = 0;
  for (let i = 0; i < 100 && !r.looping; i++) {
    const d = r.next('net');
    if (d.act === 'retry') quick++;
    else if (d.act === 'source') r.moved();
  }
  assert.equal(quick, MAX);
  for (let n = 1; n <= 50; n++) {
    assert.equal(r.next('net').act, 'source'); // inside a round: next source at once, no same-source hammering
    assert.deepEqual(r.next('nosrc'), { act: 'round', delay: ROUND_MS, n }); // all tried: wait, new round
    r.moved(); // the round starts on a source again
    assert.equal(r.next('busy').act, 'round');
    assert.equal(r.next('load').act, 'round');
    n += 2;
  }
  r.reset(); // played smoothly / user Retry: quick tries again
  assert.ok(!r.looping);
  assert.equal(r.tries, 0);
  assert.deepEqual(r.next('net'), { act: 'retry', delay: NET[0] });
});

test('VodPlayer wiring: releases before reopening, keeps the spot, no timers on the happy path', () => {
  const s = src('./VodPlayer.svelte');
  const later = s.slice(s.indexOf('function later('), s.indexOf('function armStall('));
  assert.ok(later.indexOf('teardown()') < later.indexOf('release(false)'), 'old stream stops first');
  assert.match(later, /rel\.then\(\(\) => my === token && start\(mode\)\)/); // reopen only after the release
  assert.match(later, /resumeAt = p/); // last spot, not from the start
  assert.match(s, /clearTimeout\(retryT\);\n\s*clearInterval\(retryI\);\n\s*clearTimeout\(stallT\);/); // teardown drops a pending retry
  assert.match(s, /const onWaiting = \(\) => \(\(buffering = true\), \(steadyAt = 0\), armStall\(\)\);/); // dev119: named (native facade too)
  assert.match(s, /onwaiting=\{onWaiting\}/);
  assert.doesNotMatch(s, /error = tt\(d\.type === Hls/); // fatal hls errors go through fail()
  const rnd = s.slice(s.indexOf('function round('), s.indexOf('function armStall('));
  assert.ok(rnd.indexOf('teardown()') < rnd.indexOf('release(false)'), 'loop: old stream stops first');
  assert.ok(rnd.indexOf('await rel') < rnd.indexOf('sm.again(base)'), 'loop: released before the new round');
  assert.ok(rnd.indexOf('sm.again(base)') < rnd.indexOf('reSource()'), 'loop: failed marks cleared, then every source');
  assert.match(rnd, /resumeAt = p/);
  assert.match(s, /clearInterval\(retryI\)/); // countdown dropped on teardown (unmount, Back, new pick)
  assert.match(s, /const retry = \(\) => pickMode\(mode\)/); // manual Retry: pickMode resets the counts
  assert.match(s.slice(s.indexOf('async function pickMode('), s.indexOf('const retry =')), /rt\.reset\(\)/);
});

test('provider 5xx: server hold read from its 502 body, waits respect it', () => {
  assert.deepEqual(upOf({ reason: 'upstream', status: 500, retry: 5 }), { up: 500, wait: 5000 });
  assert.deepEqual(upOf({ reason: 'busy', status: 503 }), {});
  assert.deepEqual(upOf({ error: 'upstream error' }), {});
  assert.deepEqual(upOf(null), {});
  const r = createRetry();
  assert.deepEqual(r.next('net', { up: 500, wait: 2000 }), { act: 'retry', delay: 2000 }); // hold > 1 s rule
  assert.deepEqual(r.next('net', { up: 500, wait: 1000 }), { act: 'retry', delay: NET[1] }); // rule > hold
});

test('provider 5xx on every source: a few rounds, then a clear error (no endless hammering)', () => {
  const r = createRetry();
  const up = { up: 500, wait: 30000 };
  let d,
    rounds = 0;
  for (let i = 0; i < 100; i++) {
    d = r.next('net', up);
    if (d.act === 'source') d = r.next('nosrc', up);
    if (d.act === 'round') rounds++;
    if (d.act === 'fail') break;
  }
  assert.deepEqual(d, { act: 'fail', up: 500 });
  assert.ok(rounds >= 1 && rounds <= UP_ROUNDS + 1, String(rounds));
  // dev132: non-provider failures on every source end too, with "no source plays" (never a silent endless loop)
  const q = createRetry();
  let e,
    qr = 0;
  for (let i = 0; i < 100; i++) {
    e = q.next('net', i % 2 ? up : {});
    if (e.act === 'source') e = q.next('nosrc', i % 2 ? up : {});
    if (e.act === 'round') qr++;
    if (e.act === 'fail') break;
  }
  assert.deepEqual(e, { act: 'fail', nosrc: true });
  assert.equal(qr, UP_ROUNDS);
  r.reset();
  assert.equal(r.next('net', up).act, 'retry');
});

test('VodPlayer passes the server hold to the retry rules', () => {
  const v = src('./VodPlayer.svelte');
  assert.match(v, /upOf\(jsonOf\(d\.networkDetails\)\)/);
  assert.match(v, /rt\.next\(kind, opt\)/);
  assert.match(v, /rt\.next\('nosrc', opt\)/);
  assert.match(v, /vod\.err\.provider/);
});

test('dev78 start watchdog: no endless Starting', () => {
  // longer than the server's own first segment rescue (stall reopen 8 s x3, job restart at 20 s, 40 s segment wait)
  assert.ok(START_MS >= 60000 && START_MS <= 120000);
  const v = src('./VodPlayer.svelte');
  assert.match(v, /startT = setTimeout\(/);
  assert.match(v, /!startMs && video && !video\.paused\) video === nv \? toWeb\(true, 'err', 'start'\) : fail\('net', tt\('vod\.err\.start'\)/); // dev119: native -> web (dev120: + reason)
  assert.match(v, /clearTimeout\(startT\);\n    steadyAt = 0;/); // teardown
  assert.match(v, /clearTimeout\(startT\);\n    steadyAt = performance\.now\(\);/); // onPlaying (dev119: named)
});

test('dev132: every source failing, round after round: the error after UP_ROUNDS rounds; busy in between resets', () => {
  const r = createRetry();
  for (let i = 0; i < MAX; i++) r.next('busy'); // into the loop
  let rounds = 0,
    d;
  for (let i = 0; i < 20; i++) {
    d = r.next('net');
    if (d.act === 'source') d = r.next('nosrc');
    if (d.act === 'fail') break;
    rounds++;
  }
  assert.deepEqual(d, { act: 'fail', nosrc: true });
  assert.equal(rounds, UP_ROUNDS);
  const q = createRetry();
  for (let i = 0; i < 30; i++) {
    let e = q.next('net');
    if (e.act === 'source') e = q.next('nosrc');
    if (i % 3 === 0) e = q.next('busy'); // a busy round (passing): the count starts over
    assert.notEqual(e.act, 'fail');
  }
  r.reset();
  assert.equal(r.next('net').act, 'retry');
});

test('1.3.3.3-dev3 VodPlayer: a failed hand pick falls back like Auto, with a notice; nosrc error text', () => {
  const v = src('./VodPlayer.svelte');
  assert.doesNotMatch(v, /pickedFail|tryAnother|st\.pick/);
  assert.match(v, /if \(await srcFail\(\)\) return rt\.moved\(\);/);
  assert.match(v, /d\.fellBack\) showNote\(tt\('providers\.failedNext'/);
  assert.match(v, /d\.nosrc \? tt\('vod\.err\.nosrc'\)/);
  const en = JSON.parse(src('./locales/en.json'));
  assert.ok(en.vod.err.nosrc && en.providers.failedNext.includes('{name}'));
});

test('stuck provider slot: its own message, no retry loop', () => {
  assert.deepEqual(upOf({ reason: 'upstream', status: 460, retry: 60, stuck: true }), { up: 460, stuck: true });
  assert.match(src('./VodPlayer.svelte'), /opt\.stuck \? \{ act: 'fail', stuck: true \}/);
  assert.match(src('./VodPlayer.svelte'), /tt\('vod\.err\.stuck'\)/);
});
