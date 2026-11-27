import { test } from 'node:test';
import assert from 'node:assert/strict';
import { progIndex, progSearch, PQ_MAX } from './guidesearch.js';
import { foldName } from './searchq.js';

const H = 3600000;

test('programme search: fold (accents, apostrophes), skips ended / placeholder, by start, chans', () => {
  const now = 10 * H;
  const parsed = {
    1: [
      { title: 'Grey’s Anatomy', s: 8 * H, e: 9 * H }, // ended
      { title: "Grey's Anatomy", s: 11 * H, e: 12 * H },
    ],
    2: [
      { title: 'Café Society', s: 9.5 * H, e: 10.5 * H },
      { title: 'Nothing', none: true, s: 0, e: 99 * H },
    ],
    3: [{ title: 'Greys Anatomy', s: 10 * H, e: 11 * H }],
  };
  const idx = progIndex(parsed, foldName);
  assert.equal(idx.titles.length, 2); // one fold per distinct title (apostrophe forms are one)
  const r = progSearch(idx, foldName('greys'), now);
  assert.deepEqual(r.hits.map((h) => [h.cid, h.p.s]), [['3', 10 * H], ['1', 11 * H]]);
  assert.deepEqual([...r.chans].sort(), ['1', '3']);
  assert.equal(progSearch(idx, foldName('cafe'), now).hits[0].cid, '2');
  assert.equal(progSearch(idx, 'g', now), null); // 1 char: channel search only
  assert.equal(progSearch(idx, foldName('nothing'), now).hits.length, 0); // "no data" placeholder never matches
});

test('programme search: 1500 channels x 24 programmes stays well under 100 ms (index + a keystroke)', () => {
  const words = ['News', 'Live', 'Football', 'Movie', 'Kids', 'Weather', 'Late Show', 'Cooking', 'Drama', 'Quiz'];
  const parsed = {};
  for (let c = 0; c < 1500; c++) {
    parsed[c] = Array.from({ length: 24 }, (_, i) => ({ title: `${words[(c + i) % 10]} ${(c * 7 + i) % 400} Édition`, s: i * H, e: (i + 1) * H }));
  }
  const t0 = performance.now();
  const idx = progIndex(parsed, foldName);
  const t1 = performance.now();
  const r = progSearch(idx, foldName('football 12'), 0);
  const t2 = performance.now();
  for (const q of ['fo', 'foo', 'foot', 'footb', 'news', 'edition']) progSearch(idx, foldName(q), 0);
  const t3 = performance.now();
  assert.ok(r.hits.length > 0 && r.hits.length <= PQ_MAX);
  assert.ok(t1 - t0 < 100, `index ${t1 - t0} ms`);
  assert.ok(t2 - t1 < 30, `search ${t2 - t1} ms`);
  console.log(`guide prog search: index ${(t1 - t0).toFixed(1)} ms, key ${(t2 - t1).toFixed(2)} ms, 6 keys ${(t3 - t2).toFixed(1)} ms`);
});
