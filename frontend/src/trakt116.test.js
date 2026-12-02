// dev116 (F7): Trakt scrobble + watchlist, frontend wiring (source checks: no extra requests when unlinked).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const src = (p) => readFileSync(new URL(p, import.meta.url), 'utf8');

test('player: ev rides on the resume report (no new request), stop on close / end / pagehide', () => {
  const v = src('./VodPlayer.svelte');
  assert.match(v, /const ev = end \|\| stop \? 'stop' : video\.paused \? 'pause' : 'play';/);
  assert.match(v, /pos: Math\.round\(p\), dur: Math\.round\(d\), ev \}/);
  assert.match(v, /report\(true, false, true\);\s+release\(true\)/);
  assert.match(v, /if \(!ended\) report\(false, false, true\);/);
  assert.doesNotMatch(v, /api\/trakt/);
});

test('profiles flag drives everything; row + toggle only when linked', () => {
  assert.match(src('./profiles.svelte.js'), /P\.trakt = d\.trakt \| 0;/);
  const dc = src('./DashCatalog.svelte');
  assert.match(dc, /\{#if PF\.trakt === 2\}\s+\{#await import\('\.\/trakt\.svelte\.js'\)/);
  const ti = src('./Title.svelte');
  assert.match(ti, /const trk = \$derived\(PF\.trakt === 2 && !kidOf\(\)\);/);
  assert.match(ti, /if \(trk\) loadTrakt\(\);/);
  const cb = src('./catboxes.js');
  assert.match(cb, /trakt: tx\('catalog\.box\.trakt'/);
  assert.match(src('./trakt.svelte.js'), /titleList\('\/api\/trakt\/watchlist'\)/);
});

test('settings: section lazy, never for kids, admin part web only; strings present', () => {
  const s = src('./Settings.svelte');
  assert.match(s, /\{#if !PR\.k\.kids\[PR\.active\] && \(PR\.trakt \|\| \(shows\(who, 'trakt'\) && !TV\)\)\}/);
  assert.match(s, /lazy\(import\('\.\/TraktSettings\.svelte'\), 'trakt'\)/);
  assert.match(src('./access.js'), /'osubs', 'trakt'\]/);
  const en = JSON.parse(src('./locales/en.json'));
  for (const k of ['title', 'hint', 'link', 'unlink', 'step', 'linked']) assert.ok(en.trakt[k], k);
  assert.match(en.trakt.hint, /Nothing is imported/);
  assert.ok(en.title.traktAdd && en.catalog.box.trakt);
  const ts = src('./TraktSettings.svelte');
  assert.match(ts, /if \(P\.trakt\) load\(\);/); // no request when no app key
  assert.doesNotMatch(ts, /secret\s*=\s*j\./); // never reads a secret back
});
