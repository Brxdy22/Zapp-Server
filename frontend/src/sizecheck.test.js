// node --test frontend/src/sizecheck.test.js (tools/size-check.mjs logic: npm run size)
import test from 'node:test';
import assert from 'node:assert/strict';
import { staticImports, graph, entryOf, checkDist, KB } from '../tools/size-check.mjs';

const html = '<script>x</script><script type="module" crossorigin src="/assets/index-AB12.js"></script>';
const big = (n) => 'x'.repeat(n);

test('staticImports: static import / export from, never dynamic import()', () => {
  const code = 'import{a as b}from"./app-1.js";import"./side-2.js";export{c}from"./re-3.js";const m=()=>import("./lazy-4.js");';
  assert.deepEqual(staticImports(code).sort(), ['app-1.js', 're-3.js', 'side-2.js']);
});

test('entryOf + graph', () => {
  assert.equal(entryOf(html), 'index-AB12.js');
  assert.equal(entryOf('<html></html>'), null);
  const F = { 'a.js': 'import"./b.js";import("./c.js")', 'b.js': 'import"./a.js"', 'c.js': '' };
  assert.deepEqual([...graph('a.js', (f) => F[f] ?? null)].sort(), ['a.js', 'b.js']);
});

function dist(F) {
  return [html, Object.keys(F), (f) => F[f] ?? null];
}

test('passes under budget, lazy hls is fine', () => {
  const F = {
    'index-AB12.js': 'import"./app-1.js";const h=()=>import("./hls.light-Z9.js");',
    'app-1.js': 'let a=1',
    'hls.light-Z9.js': '"hlsManifestLoading"',
    'tvnav-T1.js': 'import"./index-AB12.js";import"./numentry-N.js"',
    'numentry-N.js': big(100),
    'TvHome-H1.js': 'import"./CatSearch-C1.js"',
    'CatSearch-C1.js': 'let s',
  };
  const r = checkDist(...dist(F));
  assert.equal(r.ok, true, r.errors.join());
  assert.deepEqual(r.stats.hls, []);
  assert.deepEqual(r.stats.tvFiles, ['CatSearch-C1.js', 'TvHome-H1.js', 'app-1.js', 'index-AB12.js', 'numentry-N.js', 'tvnav-T1.js']);
});

test('fails: hls in the entry graph (by name or by content)', () => {
  const byName = checkDist(...dist({ 'index-AB12.js': 'import"./hls.light-Z9.js"', 'hls.light-Z9.js': '' }));
  assert.equal(byName.ok, false);
  assert.match(byName.errors.join(), /hls\.js in the entry graph: hls\.light-Z9\.js/);
  const inlined = checkDist(...dist({ 'index-AB12.js': 'const e="hlsManifestLoading"' }));
  assert.equal(inlined.ok, false);
});

test('fails: entry raw / gz over budget, TV first load over budget', () => {
  const raw = checkDist(...dist({ 'index-AB12.js': big(191 * KB) }));
  assert.match(raw.errors.join(), /entry raw/);
  assert.doesNotMatch(raw.errors.join(), /entry gz/); // repeated text gzips small
  let s = 1;
  const nx = () => ((s ^= s << 13), (s ^= s >>> 17), (s ^= s << 5), s >>> 0); // xorshift32: text gzip cannot shrink much
  const rnd = Array.from({ length: 80 * KB }, () => String.fromCharCode(33 + (nx() % 90))).join('');
  const gz = checkDist(...dist({ 'index-AB12.js': rnd }), { entryGz: 10 * KB, entryRaw: 190 * KB, tvRaw: 330 * KB });
  assert.match(gz.errors.join(), /entry gz/);
  const tv = checkDist(...dist({ 'index-AB12.js': 'a', 'tvnav-T1.js': big(200 * KB), 'TvHome-H1.js': big(131 * KB) }));
  assert.equal(tv.ok, false);
  assert.match(tv.errors.join(), /TV first load/);
  assert.match(tv.lines.join(), /not found: CatSearch/);
});

test('no entry -> fail', () => {
  assert.equal(checkDist('<html></html>', [], () => null).ok, false);
});
