// node --test frontend/src/rc1fix.test.js : 1.0-rc1 audit fixes (kid status poll, slot ask signal, REC dot clock,
// Recordings flip refresh + picture shape, Live now keys)
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { nextEdge } from './dvrcore.js';
import { nextFlip } from './reclist.js';
import { cardKeys } from './sports-core.js';

const read = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');

test('kid profile: a refused POST /api/sync falls back to GET (poll still starts)', () => {
  const s = read('./data.svelte.js');
  assert.match(s, /if \(postNo\) method = 'GET';/);
  assert.match(s, /r\.status === 403 && method === 'POST'[\s\S]{0,200}postNo = true;[\s\S]{0,60}method = 'GET';[\s\S]{0,60}r = await fetch\(spQuery\(\), \{ method \}\)/);
});

test('slot ask: the status poll tag wakes an ask read, answer names its tile', () => {
  const d = read('./data.svelte.js');
  assert.match(d, /if \(st\.ask\) dispatchEvent\(new CustomEvent\('zappask', \{ detail: st\.ask \}\)\)/);
  const v = read('./dvr.svelte.js');
  assert.match(v, /addEventListener\('zappask'/);
  assert.match(v, /if \(!tag \|\| tag === askTag\) return;/); // once per new ask
  assert.match(v, /if \(open && !DV\.dlg && !document\.hidden\) readAsks\(\);/);
  assert.match(v, /\{ answer: choice, ch, v: tileVid\(ti\) \}/);
  assert.match(read('./player.svelte.js'), /export const tileVid = vid;/);
  assert.doesNotMatch(read('./dvrcore.js'), /LIST_EVERY/);
  assert.doesNotMatch(v, /setInterval/); // no new polling loop
});

test('nextEdge: ms to the next mark start / end', () => {
  const m = [
    { s: 1000, e: 2000 },
    { s: 5000, e: 9000 },
  ];
  assert.equal(nextEdge(m, 0), 1000);
  assert.equal(nextEdge(m, 1500), 500); // the running one ends
  assert.equal(nextEdge(m, 2500), 2500);
  assert.equal(nextEdge(m, 9500), Infinity);
  assert.equal(nextEdge([], 0), Infinity);
  assert.match(read('./dvr.svelte.js'), /edgeT = w === Infinity \? 0 : setTimeout\(\(\) => \(DV\.ver\+\+, edge\(\)\)/);
});

test('nextFlip: Recordings re-reads when a scheduled item starts or a recording ends', () => {
  const now = 100_000_000;
  const it = [
    { status: 'scheduled', start: now / 1000 + 60, end: now / 1000 + 600 },
    { status: 'recording', start: now / 1000 - 60, end: now / 1000 + 30 },
    { status: 'completed', start: 1, end: 2 },
  ];
  assert.equal(nextFlip(it, now), 30000);
  assert.equal(nextFlip(it.slice(0, 1), now), 60000);
  assert.equal(nextFlip([{ status: 'scheduled', start: now / 1000 - 10 }], now), 0); // just due: at once
  assert.equal(nextFlip([{ status: 'scheduled', start: now / 1000 - 3600 }], now), Infinity); // long past: no loop
  assert.equal(nextFlip(null, now), Infinity);
  const r = read('./Recordings.svelte');
  assert.match(r, /const w = nextFlip\(items, Date\.now\(\)\);/);
  assert.match(r, /return \(\) => clearTimeout\(ft\);/);
});

test('Recordings picture: square corners (no pill blob, status chip not cut)', () => {
  const r = read('./Recordings.svelte');
  assert.match(r, /\.pic \{[^}]*border-radius: 0;/);
});

test('Live now: unique card keys when one channel has two games', () => {
  const k = cardKeys([
    { cid: 4, t: 10, a: 'Hawks', h: 'Owls' },
    { cid: 4, t: 20, a: 'Bears', h: 'Lions' },
    { cid: 4, t: 10, a: 'Hawks', h: 'Owls' },
    { cid: 5 },
  ]).map(([x]) => x);
  assert.equal(new Set(k).size, 4);
  assert.match(read('./LiveNow.svelte'), /\{#each g.items as \[k, e\] \(k\)\}/);
});

test('Live now: stripe stage (white new, blue half, orange late, red late+close, fin) + league groups', async () => {
  const { stage, leagueGroups } = await import('./sports-core.js');
  assert.equal(stage({ st: 'pre' }), 'pre');
  assert.equal(stage({ st: 'in', pg: 10 }), 'white');
  assert.equal(stage({ st: 'in', pg: 50 }), 'blue');
  assert.equal(stage({ st: 'in', pg: 80 }), 'orange');
  assert.equal(stage({ st: 'in', late: true, pg: 70, close: true }), 'red');
  assert.equal(stage({ st: 'in', pg: 40, close: true }), 'blue');
  assert.equal(stage({ st: 'post', close: true }), 'fin');
  const g = leagueGroups([['a', { league: 'nba', lg: 'NBA', st: 'in' }], ['b', { league: 'nfl', lg: 'NFL', st: 'post' }], ['c', { league: 'nba', lg: 'NBA', st: 'pre' }]]);
  assert.deepEqual(g.map((x) => [x.id, x.items.length, x.n]), [['nba', 2, 2], ['nfl', 1, 0]]);
});
