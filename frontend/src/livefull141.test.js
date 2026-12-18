// dev141: #/live/<ch>/full deep link route (livefull.js)
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { liveFull } from './livefull.js';

test('full-screen live route: only the exact shape', () => {
  assert.equal(liveFull('#/live/12/full'), 12);
  assert.equal(liveFull('#/live/12/full/'), 12);
  assert.equal(liveFull('#live/7/full'), 7);
  assert.equal(liveFull('#/live/12/full?x=1'), 12);
  for (const h of ['#/live/12', '#/live', '#/live/0/full', '#/live/abc/full', '#/live/12/fullx', '#/vod/movie/12/full',
    '#/live/12/full/more', '', null, undefined, '#/live/1234567890/full'])
    assert.equal(liveFull(h), null, String(h));
});

// Phase 2: guide OK on TV = play + full at once when tvcfg okFull (default on); off = the old two-step
test('guide okRow: okFull -> first OK plays and goes full (lnPlay path), two-step kept otherwise', () => {
  const g = readFileSync(new URL('./Guide.svelte', import.meta.url), 'utf8');
  assert.match(g, /import \{ okFull \} from '\.\/tvcfg\.js'/);
  const ok = g.slice(g.indexOf('function okRow('), g.indexOf('function rowActs('));
  assert.ok(ok.indexOf('MV.pick') < ok.indexOf('okFull()'), 'multiview pick first');
  assert.match(ok, /if \(P\.ch\?\.id === row\.ch\.id\) return \(P\.full = true\)/); // already on: full only, no restart
  assert.match(ok, /playRow\(row\);\s*if \(TV && okFull\(\)\) \(fullFor = row\.ch\.id\), \(fromFor = null\);/);
  const ln = g.slice(g.indexOf('function lnPlay('), g.indexOf('function playRow('));
  assert.match(ln, /playRow\(\{ ch \}\);\s*fullFor = ch\.id;/); // same path
  assert.match(ln, /if \(P\.ch\?\.id === fullFor && !P\.off\) \(P\.fullFrom = fromFor\), \(P\.full = true\);/);
  // tvnum digits stay a plain tune (no forced full screen)
  assert.match(g, /go: \(c\) => playRow\(\{ ch: c \}\)/);
});
