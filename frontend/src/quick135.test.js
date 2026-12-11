// dev135 quick title pages: a pending details body is asked again a few times; TV / data saver / slow links
// look the trailer up only when the Trailer button asks (web autoplay unchanged).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');

test('Title.svelte: pending body re-asked, bounded, timer cleared on leave', () => {
  const s = src('./Title.svelte');
  assert.match(s, /const PEND = \[1500, 4000, 10000\];/);
  assert.match(s, /if \(x\.pending && again < PEND\.length\) tm = setTimeout\(get, PEND\[again\+\+\]\);/);
  assert.match(s, /return \(\) => \(\(alive = false\), clearTimeout\(tm\)\);/);
  assert.match(s, /if \(!c\.pending\) return;/); // a cached pending body is asked again on revisit
  assert.match(s, /!\(again && d\) && \(err =/); // a failed re-ask never blanks a shown page
});

test('Title.svelte: lazy trailer lookup on TV / saveData / slow link only', () => {
  const s = src('./Title.svelte');
  assert.match(s, /const trLazy = TV \|\| !!navigator\.connection\?\.saveData \|\| /);
  assert.match(s, /\$effect\(\(\) => \{\n\s*if \(trLazy\) return;\n\s*if \(trId \|\| !d\?\.tmdb/);
  assert.match(s, /\{#if trCan \|\| trAsk\}/);
  assert.match(s, /if \(!trId && trAsk\) \{/);
  // web autoplay path untouched: same gate + timer
  assert.match(s, /const trAuto = \$derived\(!trBad && gate\(trBase\)\);/);
  assert.match(s, /setTimeout\(\(\) => \(stop = whenIdle\(\(\) => \(trReady = true\), 1000\)\), 1500\)/);
});
