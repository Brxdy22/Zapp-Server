// dev136 title page pre-warm (warm.js + its Title / play hooks): delayed + idle, one request, abort + DELETE on
// leave, kept on Play of that title, replaced by a newer one, web only (no TV / data saver), nothing playing.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { warmTitle, warmKeep, warmUrl, warmNow, WARM_MS } from './warm.js';

const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');

// manual clock: timers / idle callbacks run only when the test says so
function rig() {
  const calls = [];
  const timers = [];
  const f = (url, o = {}) => {
    const c = { url, o, res: null };
    calls.push(c);
    return new Promise((ok, no) => {
      c.res = ok;
      o.signal?.addEventListener('abort', () => no(new Error('abort')));
    });
  };
  const set = (fn, ms) => {
    const t = { fn, ms, on: true };
    timers.push(t);
    return t;
  };
  const clear = (t) => t && (t.on = false);
  const idle = (fn) => {
    const t = { fn, on: true };
    timers.push(t);
    return () => (t.on = false);
  };
  const tick = () => {
    for (const t of timers.splice(0)) if (t.on) t.fn();
  };
  return { calls, f, set, clear, idle, tick, timers, o: { f, set, clear, idle } };
}
const flush = () => new Promise((r) => setTimeout(r, 0));

test('warmUrl: movie / episode paths', () => {
  assert.equal(warmUrl('movie', 5), '/api/vod/movies/5/warm');
  assert.equal(warmUrl('episode', 7), '/api/vod/episodes/7/warm');
  assert.ok(WARM_MS >= 600 && WARM_MS <= 800);
});

test('quick back-navigation costs nothing', () => {
  const r = rig();
  const leave = warmTitle('movie', 5, r.o);
  assert.equal(r.timers[0].ms, WARM_MS);
  leave(); // before the delay: no request at all
  r.tick();
  r.tick();
  assert.equal(r.calls.length, 0);
});

test('delay, then idle, then one GET; leaving in flight aborts + DELETE (keepalive)', async () => {
  const r = rig();
  const leave = warmTitle('movie', 5, r.o);
  r.tick(); // delay done -> idle armed
  assert.equal(r.calls.length, 0);
  r.tick(); // idle -> request
  assert.equal(r.calls.length, 1);
  assert.equal(r.calls[0].url, '/api/vod/movies/5/warm');
  const sig = r.calls[0].o.signal;
  leave();
  assert.ok(sig.aborted);
  assert.equal(r.calls.length, 2);
  assert.deepEqual([r.calls[1].url, r.calls[1].o.method, r.calls[1].o.keepalive], ['/api/vod/movies/5/warm', 'DELETE', true]);
  await flush();
  assert.equal(warmNow(), null);
});

test('answered warm: leaving sends nothing', async () => {
  const r = rig();
  const leave = warmTitle('episode', 9, r.o);
  r.tick();
  r.tick();
  r.calls[0].res({ ok: true });
  await flush();
  leave();
  assert.equal(r.calls.length, 1);
});

test('Play of the warm title keeps it (no abort, no DELETE); Play of another title does not', async () => {
  const r = rig();
  const leave = warmTitle('movie', 5, r.o);
  r.tick();
  r.tick();
  warmKeep('movie', 6); // another title: no effect
  warmKeep('movie', 5);
  leave();
  assert.equal(r.calls.length, 1);
  assert.equal(r.calls[0].o.signal.aborted, false);
  r.calls[0].res({ ok: true });
  await flush();
  assert.equal(warmNow(), null);
  const r2 = rig();
  const leave2 = warmTitle('movie', 7, r2.o);
  r2.tick();
  r2.tick();
  warmKeep('episode', 7); // same id, other kind: not kept
  leave2();
  assert.equal(r2.calls.length, 2);
  await flush();
});

test('a new warm replaces the one in flight (one at a time)', async () => {
  const r = rig();
  warmTitle('movie', 5, r.o);
  r.tick();
  r.tick();
  const leaveB = warmTitle('movie', 6, r.o);
  r.tick();
  r.tick();
  assert.ok(r.calls[0].o.signal.aborted);
  assert.equal(r.calls[1].o.method, 'DELETE');
  assert.equal(r.calls[2].url, '/api/vod/movies/6/warm');
  assert.equal(warmNow().key, 'movie:6');
  leaveB();
  await flush();
});

test('Title.svelte: web only, nothing playing, one key, idle helper; play() keeps the warm', () => {
  const s = src('./Title.svelte');
  assert.match(s, /import \{ warmTitle \} from '\.\/warm\.js';/);
  assert.match(s, /!TV && !trEnv\.saveData && d && target && !playing && !trEnv\.vod && !trEnv\.live \? `\$\{target\.kind\}:\$\{target\.id\}` : ''/);
  assert.match(s, /if \(!warmKey\) return;/);
  assert.match(s, /return warmTitle\(k, \+i, \{ idle: whenIdle \}\);/);
  const v = src('./vod.svelte.js');
  assert.match(v, /export function play\(kind, id, fromStart = false\) \{\n\s*warmKeep\(kind, id\);/);
});
