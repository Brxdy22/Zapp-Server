// node --test frontend/src/vodretry.test.js
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createRetry, kindOf, NET, LAST, BUSY, LOAD, MAX } from './vodretry.js';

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

test('net: same source with backoff, then the next source, then one last try, then fail', () => {
  const r = createRetry();
  assert.deepEqual(r.next('net'), { act: 'retry', delay: NET[0] });
  assert.deepEqual(r.next('net'), { act: 'retry', delay: NET[1] });
  assert.deepEqual(r.next('net'), { act: 'source' });
  assert.deepEqual(r.next('nosrc'), { act: 'retry', delay: LAST });
  assert.deepEqual(r.next('net'), { act: 'source' });
  assert.deepEqual(r.next('nosrc'), { act: 'fail' });
  assert.equal(r.tries, 3);
  assert.ok(NET[0] < NET[1] && NET[1] < LAST);
});

test('moved to another source: it gets its own same-source tries', () => {
  const r = createRetry();
  r.next('net');
  r.next('net');
  assert.equal(r.next('net').act, 'source');
  r.moved();
  assert.deepEqual(r.next('net'), { act: 'retry', delay: NET[0] });
});

test('busy and load: a little later, capped', () => {
  const r = createRetry();
  assert.deepEqual(r.next('busy'), { act: 'retry', delay: BUSY[0] });
  assert.deepEqual(r.next('busy'), { act: 'retry', delay: BUSY[1] });
  assert.deepEqual(r.next('busy'), { act: 'fail' });
  assert.deepEqual(r.next('load'), { act: 'retry', delay: LOAD[0] });
  assert.deepEqual(r.next('load'), { act: 'retry', delay: LOAD[1] });
  assert.deepEqual(r.next('load'), { act: 'fail' });
});

test('hard errors never retry', () => {
  const r = createRetry();
  assert.deepEqual(r.next('hard'), { act: 'fail' });
  assert.deepEqual(r.next('what'), { act: 'fail' });
  assert.equal(r.tries, 0);
});

test('never forever: MAX tries per title across sources, reset after steady play', () => {
  const r = createRetry();
  let n = 0;
  for (let i = 0; i < 100; i++) {
    const d = r.next('net');
    if (d.act === 'retry') n++;
    else if (d.act === 'source') r.moved();
    else break;
  }
  assert.equal(n, MAX);
  assert.equal(r.next('busy').act, 'fail');
  r.reset();
  assert.equal(r.tries, 0);
  assert.equal(r.next('net').act, 'retry');
});

test('VodPlayer wiring: releases before reopening, keeps the spot, no timers on the happy path', () => {
  const s = src('./VodPlayer.svelte');
  const later = s.slice(s.indexOf('function later('), s.indexOf('function armStall('));
  assert.ok(later.indexOf('teardown()') < later.indexOf('release(false)'), 'old stream stops first');
  assert.match(later, /rel\.then\(\(\) => my === token && start\(mode\)\)/); // reopen only after the release
  assert.match(later, /resumeAt = p/); // last spot, not from the start
  assert.match(s, /clearTimeout\(retryT\);\n\s*clearTimeout\(stallT\);/); // teardown drops a pending retry
  assert.match(s, /onwaiting=\{\(\) => \(\(buffering = true\), \(steadyAt = 0\), armStall\(\)\)\}/);
  assert.doesNotMatch(s, /error = tt\(d\.type === Hls/); // fatal hls errors go through fail()
  assert.match(s, /const retry = \(\) => pickMode\(mode\)/); // manual Retry: pickMode resets the counts
  assert.match(s.slice(s.indexOf('async function pickMode('), s.indexOf('const retry =')), /rt\.reset\(\)/);
});
