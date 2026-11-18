// node --test frontend/src/extplayer.test.js
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { canExt, extItem, openExt } from './extplayer.js';

const t = (k) => k;

test('no TV app bridge: no menu item', () => {
  globalThis.window = {};
  assert.equal(canExt(), false);
  assert.deepEqual(extItem(t, 'movie', 1), []);
});

test('TV app: item, signed path, title, resume ms', async () => {
  const calls = [];
  globalThis.window = { ZappApp: { openExternal: (...a) => calls.push(a), toast: (m) => calls.push(['toast', m]) } };
  globalThis.location = { origin: 'http://zapp.lan:8080' };
  assert.equal(canExt(), true);
  const it = extItem(t, 'episode', 70);
  assert.equal(it.length, 1);
  assert.equal(it[0].label, 'watch.external');
  assert.deepEqual(extItem(t, 'movie', 0), []);
  let sent;
  const f = async (u, o) => ((sent = [u, JSON.parse(o.body)]), { ok: true, json: async () => ({ path: '/api/vod/episodes/70/play?mode=direct&st=x', title: 'Show S1E2', pos: 61.4 }) });
  assert.equal(await openExt(t, 'episode', 70, f), true);
  assert.deepEqual(sent, ['/api/tv/handoff', { kind: 'episode', id: 70 }]);
  assert.deepEqual(calls[0], ['http://zapp.lan:8080/api/vod/episodes/70/play?mode=direct&st=x', 'Show S1E2', 61400]);
  // kid refusal / network trouble / odd answer: a toast, no intent
  for (const bad of [async () => ({ ok: false, status: 403 }), async () => Promise.reject(new Error('x')), async () => ({ ok: true, json: async () => ({ path: 'http://evil/x' }) })]) {
    calls.length = 0;
    assert.equal(await openExt(t, 'movie', 2, bad), false);
    assert.deepEqual(calls, [['toast', 'watch.externalFail']]);
  }
});

test('menus offer it: movie title, history, Continue watching, episodes', () => {
  const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');
  assert.match(src('./titleacts.js'), /extItem\(t, 'movie', id\)/);
  assert.match(src('./titleacts.js'), /extItem\(t, r\.kind, r\.id\)/);
  assert.match(src('./ContCards.svelte'), /extItem\(t, c\.kind, c\.id\)/);
  assert.match(src('./Episodes.svelte'), /extItem\(t, 'episode', e\.id\)/);
});
