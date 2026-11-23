import { test } from 'node:test';
import assert from 'node:assert/strict';
import { lastEpKeys, migrateLastEp, remapAsk, remapDue, remapLastEp, lastEpMoved, SEEN } from './syncfix.js';
import { refetchPages, mergePages } from './pages.js';
import { partRows, remapLine } from './syncparts.js';

function store(init = {}) {
  const m = new Map(Object.entries(init));
  return {
    get length() {
      return m.size;
    },
    key: (i) => [...m.keys()][i] ?? null,
    getItem: (k) => (m.has(k) ? m.get(k) : null),
    setItem: (k, v) => m.set(k, String(v)),
    removeItem: (k) => m.delete(k),
    m,
  };
}
const ep = (e, t = 100) => JSON.stringify({ e, done: false, t });

test('lastEpKeys reads every profile, skips others and junk', () => {
  const ls = store({ 'zapp.lastep.100': ep(5), 'zapp.lastep.p2.101': ep(7), 'zapp.lastep.x': ep(1), 'zapp.other.1': '1', 'zapp.lastep.102': '{bad' });
  assert.deepEqual(lastEpKeys(ls).map((k) => [k.sfx, k.sid, k.v.e]), [['', 100, 5], ['.p2', 101, 7]]);
});

test('migrateLastEp moves the series key and the episode id', () => {
  const ls = store({ 'zapp.lastep.100': ep(5), 'zapp.lastep.p2.100': ep(9), 'zapp.lastep.300': ep(1) });
  assert.equal(migrateLastEp(ls, { 100: 200 }, { 5: 6 }), 2);
  assert.equal(ls.getItem('zapp.lastep.100'), null);
  assert.equal(JSON.parse(ls.getItem('zapp.lastep.200')).e, 6);
  assert.equal(JSON.parse(ls.getItem('zapp.lastep.p2.200')).e, 9);
  assert.equal(JSON.parse(ls.getItem('zapp.lastep.300')).e, 1); // untouched
});

test('migrateLastEp: a newer entry under the new id wins', () => {
  const ls = store({ 'zapp.lastep.100': ep(5, 10), 'zapp.lastep.200': ep(8, 50) });
  migrateLastEp(ls, { 100: 200 });
  assert.equal(JSON.parse(ls.getItem('zapp.lastep.200')).e, 8);
  assert.equal(ls.getItem('zapp.lastep.100'), null);
});

test('episode only: same key rewritten', () => {
  const ls = store({ 'zapp.lastep.100': ep(5) });
  assert.equal(lastEpMoved(ls, 'episode', 5, 6), 1);
  assert.equal(JSON.parse(ls.getItem('zapp.lastep.100')).e, 6);
  assert.equal(lastEpMoved(ls, 'movie', 5, 6), 0);
  assert.equal(lastEpMoved(ls, 'series', 100, 101), 1);
  assert.ok(ls.getItem('zapp.lastep.101'));
});

test('remapDue / remapAsk', () => {
  assert.equal(remapDue(0, 0), false);
  assert.equal(remapDue(10, 0), true);
  assert.equal(remapDue(10, 10), false);
  assert.equal(remapDue(11, 10), true);
  assert.equal(remapAsk(store()), null);
  assert.deepEqual(remapAsk(store({ 'zapp.lastep.1': ep(5), 'zapp.lastep.p3.1': ep(5) })), { series: [1], episode: [5] });
});

test('remapLastEp: no keys = no request, mvat remembered; keys = one request', async () => {
  let n = 0;
  const f = async () => (n++, { series: { 1: 2 }, episode: {} });
  const a = store();
  assert.equal(await remapLastEp(50, a, f), 0);
  assert.equal(n, 0);
  assert.equal(a.getItem(SEEN), '50');
  const b = store({ 'zapp.lastep.1': ep(5), [SEEN]: '40' });
  assert.equal(await remapLastEp(40, b, f), 0); // not newer: nothing
  assert.equal(n, 0);
  assert.equal(await remapLastEp(60, b, f), 1);
  assert.equal(n, 1);
  assert.ok(b.getItem('zapp.lastep.2'));
  assert.equal(b.getItem(SEEN), '60');
  const c = store({ 'zapp.lastep.1': ep(5) });
  assert.equal(await remapLastEp(60, c, async () => null), 0); // failed: asked again later
  assert.equal(c.getItem(SEEN), null);
});

test('refetchPages keeps page order, bounded concurrency, rejects on a failure', async () => {
  let live = 0;
  let peak = 0;
  const get = async (p) => {
    live++;
    peak = Math.max(peak, live);
    await new Promise((r) => setTimeout(r, (5 - p) * 2));
    live--;
    return { page: p, items: [{ id: p }] };
  };
  const out = await refetchPages(1, 6, get, 3);
  assert.deepEqual(out.map((x) => x.page), [1, 2, 3, 4, 5, 6]);
  assert.ok(peak <= 3);
  await assert.rejects(refetchPages(0, 2, async (p) => (p === 1 ? Promise.reject(new Error('x')) : {})));
  assert.deepEqual(await refetchPages(0, 0, async (p) => p), [0]);
});

test('mergePages drops repeats and id-less cards', () => {
  const k = (c) => `${c.kind}:${c.id}`;
  const got = mergePages([{ items: [{ kind: 'movie', id: 1 }, { kind: 'movie', id: 2 }] }, { items: [{ kind: 'movie', id: 2 }, { kind: 'series', id: 2 }, {}] }, null], k);
  assert.deepEqual(got.map(k), ['movie:1', 'movie:2', 'series:2']);
});

test('sync panel rows and remap lines', () => {
  const d = {
    parts: { ch: { checked: 90, changed: 0 }, epg: { checked: 0, changed: 0 }, movie: { checked: 80, changed: 70, building: true } },
    remap: { movie: { mapped: 3, at: 70 }, series: null },
    titles: { movie: { pending: 2, moved: 9 } },
  };
  const rows = partRows(d, 100);
  assert.deepEqual(rows.map((r) => [r.part, r.ago, r.building]), [['ch', 10, false], ['epg', null, false], ['movie', 20, true]]);
  assert.deepEqual(remapLine(d, 'movie'), { kind: 'movie', moved: 3, pending: 2, total: 9, at: 70 });
  assert.equal(remapLine(d, 'series'), null);
  assert.equal(remapLine({ remap: { movie: { mapped: 0, at: 5 } }, titles: {} }, 'movie'), null); // all 0: shared line
  assert.deepEqual(partRows(null, 1), []);
});
