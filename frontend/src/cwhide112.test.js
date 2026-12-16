import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, writeFileSync, mkdirSync } from 'node:fs';
import { compileModule } from 'svelte/compiler';

// 1.1.2: Remove from Continue watching. watch.svelte.js (optimistic GONE, rollback, report mute) and contset.js
// (shared membership) run for real: compiled here with a stub vod.svelte.js and fetch; menus are source pins.
const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');
const dir = new URL('../node_modules/.cache/zapp-test/cwhide112/', import.meta.url);
mkdirSync(dir, { recursive: true });
writeFileSync(new URL('vod.svelte.js', dir), 'export const PL = { d: { m: {}, e: {} } }; export const VG = { n: 0, mv: 0 }; export const V = { id: null, kind: "movie" }; export let loads = 0; export const loadPlayed = () => { loads++; };\n');
writeFileSync(new URL('watch.svelte.js', dir), compileModule(src('./watch.svelte.js'), { generate: 'client', filename: 'watch.svelte.js' }).js.code);
writeFileSync(new URL('contset.js', dir), src('./contset.js'));

let reply = async () => ({ ok: true, status: 204, json: async () => [] });
const calls = [];
globalThis.fetch = (url, o) => (calls.push([url, o?.body]), reply(url, o));
const W = await import(new URL('watch.svelte.js', dir));
const C = await import(new URL('contset.js', dir));
const VOD = await import(new URL('vod.svelte.js', dir));

const LIST = [{ kind: 'movie', id: 5 }, { kind: 'episode', id: 70, sid: 9 }, { kind: 'episode', id: 71 }];
const ok = (url) => (url === '/api/vod/continue' ? { ok: true, json: async () => LIST } : { ok: true, status: 204 });

test('contSet: key per card (movie, series via sid, episode with no series)', async () => {
  reply = async (url) => ok(url);
  W.CW.n++;
  assert.deepEqual([...(await C.contSet())].sort(), ['episode:71', 'movie:5', 'series:9']);
  assert.equal(await C.contHas('series', 9), true);
  assert.equal(await C.contHas('movie', 6), false);
  assert.equal(C.contKeyOf({ kind: 'episode', id: 3, sid: null }), 'episode:3');
});

test('hideCont: gone at once (before the server answers), server told, true', async () => {
  reply = async (url) => ok(url);
  W.CW.n++;
  await C.contSet();
  const n = W.CW.n;
  calls.length = 0;
  const p = W.hideCont('movie', 5);
  assert.equal(W.isGone('movie', 5), true); // optimistic: before the POST resolves
  assert.equal(W.CW.n, n + 1); // lists reload / filter now
  assert.equal(await C.contHas('movie', 5), false); // menus too, even from a list fetched before the hide
  assert.equal(await p, true);
  assert.deepEqual(calls[0], ['/api/vod/continue/hide', JSON.stringify({ kind: 'movie', id: 5 })]);
  assert.equal(W.CW.n, n + 2); // and once more after the answer (fresh lists, played marks)
  assert.equal(W.isGone('movie', '5'), true); // string ids (routes) match
});

test('hideCont: a failed request puts it back and says false', async () => {
  for (const bad of [async (u) => (u === '/api/vod/continue' ? ok(u) : { ok: false, status: 500 }), async () => Promise.reject(new Error('offline'))]) {
    reply = bad;
    assert.equal(await W.hideCont('series', 9), false);
    assert.equal(W.isGone('series', 9), false);
  }
});

test('contHas offline: null (the title page then falls back to the resume spot)', async () => {
  reply = async () => Promise.reject(new Error('offline'));
  W.CW.n++;
  assert.equal(await C.contHas('movie', 8), null);
});

test('player open: its reports stop for the hidden title only', async () => {
  reply = async (url) => ok(url);
  VOD.V.id = 70;
  await W.hideCont('series', 9);
  assert.equal(W.muted('series:9'), true);
  assert.equal(W.muted('movie:5'), false);
  VOD.V.id = null;
  await W.hideCont('movie', 77); // nothing playing: nothing to mute
  assert.equal(W.muted('movie:77'), false);
});

test('Title page More: gate from contset (not the resume spot), status line, warm on hover / focus', () => {
  const s = src('./Title.svelte');
  assert.match(s, /M\.contHas\(cwKind, id\)/);
  assert.match(s, /if \(inCw \?\? \(!series && resumeAt\('movie', id\) > 0\)\) acts\.push\(\{ label: t\('watch\.hide'\)/);
  assert.doesNotMatch(s, /if \(at\) acts\.push\(\{ label: t\('watch\.hide'\)/);
  assert.match(s, /const el = e\.currentTarget;[\s\S]*?await import\('\.\/contset\.js'\)/); // anchor kept across the await
  assert.match(s, /t\('watch\.hidden'\) : t\('watch\.hideFail'\)/);
  assert.match(s, /onpointerenter=\{warmCw\} onfocus=\{warmCw\}/);
  const en = JSON.parse(src('./locales/en.json'));
  assert.equal(en.watch.hidden, 'Removed from Continue watching');
  assert.equal(typeof en.watch.hideFail, 'string');
});

test('grid right-click / hold menu: shared contset, entry only while in the list', () => {
  const s = src('./titleacts.js');
  assert.match(s, /import \{ contSet \} from '\.\/contset\.js';/);
  assert.doesNotMatch(s, /function contSet\(/); // no second copy
  assert.match(s, /if \(inCw \? inCw\.has\(`\$\{kind\}:\$\{id\}`\) : !series && resumeAt\('movie', id\) > 0\) items\.push\(\{ label: t\('watch\.hide'\)/);
});

test('grid menu: shows the entry for a listed title, not after it was hidden', async () => {
  reply = async (url) => ok(url);
  W.CW.n++;
  const has = async (k) => (await C.contSet()).has(k); // what openTitle checks
  assert.equal(await has('episode:71'), true);
  await W.hideCont('episode', 71);
  assert.equal(await has('episode:71'), false);
});

test('Continue watching cards drop a hidden card at once; player mutes reports', () => {
  const c = src('./ContCards.svelte');
  assert.match(c, /const vis = \$derived\(\(CW\.n, items\.filter\(\(c\) => !isGone\(\.\.\.contKey\(c\)\)\)\)\);/);
  assert.match(c, /\{#each vis as c, i/);
  const v = src('./VodPlayer.svelte');
  assert.match(v, /if \(!rec && muted\(/);
});
