// dev107 (P3): TV / Fire Stick performance. Buffers (tvbuf.js), lazy guide parse + trim + sticky edge
// (guideparse.js), descriptions on select (guidedesc.js), D-pad grid window (tvnav-core gridSpan), TV start
// (tvpreload.js, hls preload after the guide paint). Web behaviour unchanged.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { vodBuf, liveBack } from './tvbuf.js';
import { progParser, trimToday, stickX } from './guideparse.js';
import { descStore } from './guidedesc.js';
import { gridSpan, GRID_PAD } from './tvnav-core.js';
import { tvPreloadJs } from './tvpreload.js';
import { progIndex, progSearch } from './guidesearch.js';
import { foldName } from './searchq.js';

const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');
const MIN = 60000;
const PX = 4;
const T0 = Date.parse('2026-11-28T10:00:00Z');
const iso = (t) => new Date(t).toISOString().replace('.000Z', 'Z');

test('buffers: web as before, TV smaller', () => {
  assert.deepEqual(vodBuf(false), { maxBufferLength: 60, maxMaxBufferLength: 120, backBufferLength: 60 });
  const t = vodBuf(true);
  assert.equal(t.maxBufferLength, 30);
  assert.ok(t.backBufferLength >= 10 && t.backBufferLength <= 20);
  assert.equal(t.maxBufferSize, 30 * 1000 * 1000);
  assert.ok(t.maxMaxBufferLength >= t.maxBufferLength);
  assert.equal(liveBack(false), 60);
  assert.equal(liveBack(true), 30);
  assert.match(src('./VodPlayer.svelte'), /\.\.\.vodBuf\(TV\)/);
  assert.doesNotMatch(src('./VodPlayer.svelte'), /maxBufferLength: 60/);
});

// the dev106 parse, for equality checks
function oldParse(cur, win) {
  const out = {};
  for (const [cid, progs] of Object.entries(cur.channels)) {
    out[cid] = progs.map((p, j) => {
      const s = Date.parse(p.start);
      const e = Date.parse(p.end);
      const a = Math.max(s, win.s);
      const b = Math.min(e, win.e);
      return { ...p, s, e, x: ((a - win.s) / MIN) * PX, w: ((b - a) / MIN) * PX, clip: s < win.s, j };
    });
  }
  return out;
}
function guide(nch = 50, start = T0 - 3600000, hours = 13) {
  const ch = {};
  for (let c = 1; c <= nch; c++) {
    ch[c] = [];
    for (let t = start - 30 * MIN; t < start + hours * 3600000; t += (20 + (c % 4) * 10) * MIN)
      ch[c].push({ title: `P${c} ${t}`, start: iso(t), end: iso(t + (20 + (c % 4) * 10) * MIN) });
  }
  return { start: iso(start), end: iso(start + hours * 3600000), channels: ch };
}
const winOf = (g) => {
  const s = Math.floor(Date.parse(g.start) / (30 * MIN)) * 30 * MIN;
  const e = Math.ceil(Date.parse(g.end) / (30 * MIN)) * 30 * MIN;
  return { s, e, w: ((e - s) / MIN) * PX };
};

test('lazy parse: same cells as before, parsed per row on first use, memoized', () => {
  const g = guide();
  const win = winOf(g);
  const old = oldParse(g, win);
  let n = 0;
  const real = Date.parse;
  Date.parse = (x) => (n++, real(x));
  try {
    const P = progParser(g, win, PX);
    assert.equal(n, 2); // window bounds only: nothing parsed before a row asks
    const r = P.get(7);
    assert.deepEqual(r, old['7'].filter((p) => p.e > real(g.start) && p.s < real(g.end)).map((p, j) => ({ ...p, j })));
    const k = n;
    assert.equal(P.get('7'), r); // same array, no work
    assert.equal(n, k);
    assert.deepEqual(P.get(999), []);
  } finally {
    Date.parse = real;
  }
});

test('lazy parse: all() feeds the title search like before', () => {
  const g = guide(20);
  const win = winOf(g);
  const P = progParser(g, win, PX);
  const a = progSearch(progIndex(P.all(), foldName), 'p3 ', T0);
  const b = progSearch(progIndex(oldParse(g, win), foldName), 'p3 ', T0);
  assert.deepEqual(a.hits.map((h) => [h.cid, h.p.s]), b.hits.map((h) => [h.cid, h.p.s]));
  assert.equal(progParser(null, null, PX).get(1).length, 0);
});

test('trimToday: 5 min step body = the old per-minute body', () => {
  for (const m of [0, 1, 4, 7, 29, 30, 58]) {
    const now = T0 + m * MIN + 31000;
    const base = Math.floor((T0 + m * MIN) / (5 * MIN)) * 5 * MIN;
    const body = guide(5, base - 3600000, 13 + 1 / 12); // server: base-1h .. base+12h+5min
    const t = trimToday(body, now, 12);
    const exact = Math.floor(now / MIN) * MIN;
    assert.equal(t.start, iso(exact - 3600000));
    assert.equal(t.end, iso(exact + 12 * 3600000));
    assert.equal(t.channels, body.channels); // no copy
    // the parser drops what the per-minute body never had
    const P = progParser(t, winOf(t), PX);
    for (const p of P.get(1)) assert.ok(p.e > exact - 3600000 && p.s < exact + 12 * 3600000);
  }
  const exact = { start: iso(T0 - 3600000), end: iso(T0 + 12 * 3600000), channels: {} };
  assert.equal(trimToday(exact, T0, 12), exact); // an old server's body: as is
  assert.equal(trimToday(null, T0, 12), null);
});

test('stickX: same sticky cells as the raw scrollLeft, changes once per minute', () => {
  const cells = [];
  for (let a = 0; a < 200; a += 7) for (const w of [5, 10, 30, 60]) cells.push({ x: a * PX, w: w * PX });
  const pickS = (e) => cells.filter((c) => c.x < e && c.x + c.w > e);
  for (let left = 1; left < 800; left += 1.25) {
    if (left % PX === 0) continue; // exactly on a cell start: the extra one sits at its own spot (no visible change)
    assert.deepEqual(pickS(stickX(left, PX)), pickS(left), `left ${left}`);
  }
  const seen = new Set();
  for (let left = 0; left < 400; left++) seen.add(stickX(left, PX));
  assert.equal(seen.size, 100); // 400 px = 100 minutes: 100 updates, not 400
  const g = src('./Guide.svelte');
  assert.match(g, /const e = stickX\(gridEl\.scrollLeft, PX\)/);
});

test('descStore: one request per channel, row cached, bounded, offline = empty', async () => {
  const asked = [];
  const row = [{ start: 'A' }, { start: 'B' }, { start: 'C' }, { none: true }];
  const d = descStore(async (u) => (asked.push(u), { d: { A: 'about A', C: 'about C' } }), 5);
  assert.equal(d.peek(1, 'A'), undefined);
  const [a, b] = await Promise.all([d.load(1, 'A', row), d.load(1, 'B', row)]);
  assert.equal(a, 'about A');
  assert.equal(b, ''); // none for B
  assert.equal(asked.length, 1);
  assert.match(asked[0], /^\/api\/guide\/desc\?ch=1&at=A$/);
  assert.equal(d.peek(1, 'C'), 'about C'); // moving along the row: no request
  assert.equal(await d.load(1, 'C', row), 'about C');
  assert.equal(asked.length, 1);
  for (let i = 0; i < 10; i++) await d.load(2, `x${i}`, []);
  assert.ok(d.size() <= 5);
  const off = descStore(async () => Promise.reject(new Error('offline')));
  assert.equal(await off.load(1, 'A', row), '');
  assert.equal(off.peek(1, 'A'), undefined); // asked again later
});

test('Guide.svelte: lazy rows, descriptions on select, kids / DVR untouched', () => {
  const g = src('./Guide.svelte');
  assert.match(g, /const parsed = \$derived\(progParser\(cur, win, PX, MIN\)\)/);
  assert.match(g, /get progs\(\)/);
  assert.doesNotMatch(g, /Object\.entries\(cur\.channels\)/);
  assert.match(g, /progIndex\(parsed\.all\(\), fold\)/);
  assert.match(g, /descOf\(shown, dgen\)/);
  assert.match(g, /firstLine\(descOf\(info, dgen\)\)/);
  assert.match(g, /guide = trimToday\(g, Date\.now\(\), h\)/);
  assert.match(g, /fromGuide\(r\)/); // X-Zapp-Dvr markers still read
});

test('gridSpan: same near set as checking every card', () => {
  const cols = 6,
    H = 260,
    vh = 540;
  for (const n of [0, 1, 50, 2000]) {
    for (const scroll of [0, 3000, 40000, 85000]) {
      const top = (i) => Math.floor(i / cols) * H - scroll;
      const [lo, hi] = gridSpan(n, top, -2 * vh, 2 * vh);
      for (let i = 0; i < n; i++) {
        const t = top(i);
        const keep = !(t + H < -vh || t > 2 * vh); // collect()'s rect check
        if (keep) assert.ok(i >= lo && i < hi, `n ${n} scroll ${scroll} i ${i}`);
      }
      if (n === 2000) assert.ok(hi - lo <= Math.ceil((4 * vh) / H + 2) * cols + 2 * GRID_PAD); // ~130, not 2000
    }
  }
  let reads = 0;
  gridSpan(5000, (i) => (reads++, Math.floor(i / 6) * H - 100000), -1080, 1080);
  assert.ok(reads < 30); // O(log n) rect reads
});

test('tvnav: long grids windowed, Movies grid marked', () => {
  const t = src('./tvnav.js');
  assert.match(t, /const near = gridsNear\(scope, vh\)/);
  assert.match(t, /if \(near && far\(el, near\)\) continue;/);
  assert.match(src('./Movies.svelte'), /class="grid" data-nav-list data-nav-grid/);
});

test('TV start: tvnav modulepreload from the TV script, hls preload after Home settles (Phase 2)', () => {
  const html = src('../index.html');
  const tv = html.slice(html.indexOf('if (!tv) return;'));
  assert.ok(tv.indexOf('/*zapp-tv-preload*/') > 0 && tv.indexOf('/*zapp-tv-preload*/') < tv.indexOf('</script>'));
  const js = tvPreloadJs(['assets/tvnav-x.js', 'assets/tvnav-x.css']);
  assert.match(js, /l\.rel="modulepreload";l\.href="\/assets\/tvnav-x\.js"/);
  assert.match(js, /l\.rel="preload";l\.as='style';l\.href="\/assets\/tvnav-x\.css"/);
  assert.match(src('../vite.config.js'), /zappTvPreload\(\)/);
  const p = src('./player.svelte.js');
  assert.doesNotMatch(p, /addEventListener\('zappguidepaint'/); // Phase 2: TV starts on Home, no guide paint
  assert.match(p, /const start = \(\) => \(TV \? \(t = setTimeout\(go, PRE_TV\)\) : go\(\)\);/); // web: on load as before
  assert.match(p, /if \(TV\) addEventListener\('focusin', warm, true\);/); // TV: earlier on a live link focus
  assert.match(src('./Guide.svelte'), /dispatchEvent\(new Event\('zappguidepaint'\)\)/);
});
