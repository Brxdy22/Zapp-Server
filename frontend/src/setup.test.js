import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { setupRows, emptyState, TIPS, tipsKey, tipsLeft, tipsStore } from './setup.js';

const st = (r) => Object.fromEntries(r.rows.map((x) => [x.id, x.st]));
const hint = (r) => Object.fromEntries(r.rows.map((x) => [x.id, x.hint]));

test('setup rows: all good, TMDB optional off still ok', () => {
  const r = setupRows({ configured: true, reach: true, auth: true, tmdb: false, channels: 300 });
  assert.deepEqual(st(r), { dc: 'ok', auth: 'ok', tmdb: 'opt', channels: 'ok' });
  assert.equal(r.ok, true);
  assert.equal(r.rows[3].n, 300);
  assert.equal(hint(r).tmdb, 'tmdbOff');
});

test('setup rows: Dispatcharr down, login refused, unset, empty', () => {
  const down = setupRows({ configured: true, reach: false, auth: null, tmdb: true, channels: null });
  assert.deepEqual(st(down), { dc: 'bad', auth: 'wait', tmdb: 'ok', channels: 'wait' });
  assert.equal(hint(down).dc, 'dcDown');
  assert.equal(hint(down).channels, null); // no "loading" hint while down
  assert.equal(down.ok, false);
  const refused = setupRows({ configured: true, reach: true, auth: false, tmdb: false, channels: null });
  assert.equal(st(refused).auth, 'bad');
  assert.equal(hint(refused).auth, 'authBad');
  assert.equal(hint(refused).channels, 'chWait');
  const unset = setupRows({ configured: false, reach: false, auth: null, tmdb: false, channels: null });
  assert.equal(hint(unset).dc, 'dcUnset');
  const none = setupRows({ configured: true, reach: true, auth: true, tmdb: true, channels: 0 });
  assert.equal(st(none).channels, 'bad');
  assert.equal(hint(none).channels, 'chNone');
  assert.equal(none.ok, false);
  assert.equal(setupRows(undefined), null); // older server: no card
});

test('empty state: only once ready, never for a library', () => {
  assert.equal(emptyState(null), null);
  assert.equal(emptyState({ ready: false, catalog: {} }), null); // first polls: no flash
  assert.equal(emptyState({ ready: true, catalog: { channels: 0, movies: { count: 0 }, series: { count: 0 } } }), 'empty');
  assert.equal(emptyState({ ready: true, catalog: { channels: null } }), 'empty');
  assert.equal(emptyState({ ready: true, catalog: { channels: 5 } }), null);
  assert.equal(emptyState({ ready: true, catalog: { movies: { count: 3 } } }), null);
  assert.equal(emptyState({ ready: true, catalog: {}, index: { movies: { building: true } } }), 'building');
});

test('tips storage: per profile key, dismiss one, hide all, bad data', () => {
  assert.equal(tipsKey(''), 'zapp.tips');
  assert.equal(tipsKey('.p3'), 'zapp.tips.p3');
  assert.deepEqual(tipsLeft(null), TIPS);
  assert.deepEqual(tipsLeft('not json'), TIPS);
  assert.deepEqual(tipsLeft('{"a":1}'), TIPS);
  assert.deepEqual(tipsLeft('all'), []);
  const v = tipsStore(['live', 'settings']); // "mine" dismissed
  assert.deepEqual(JSON.parse(v), ['mine']);
  assert.deepEqual(tipsLeft(v), ['live', 'settings']);
  assert.equal(tipsStore([]), 'all');
  assert.equal(TIPS.length, 3);
});

test('dev73 strings exist in en.json', () => {
  const en = JSON.parse(readFileSync(new URL('./locales/en.json', import.meta.url), 'utf8'));
  const get = (k) => k.split('.').reduce((o, p) => o?.[p], en);
  const keys = ['dash.setup.title', 'dash.setup.allOk', 'dash.tips.title', 'dash.tips.hideAll', 'dash.tips.dismiss', 'dash.tips.dismissOne',
    'dash.cat.blank.title', 'dash.cat.blank.text', 'dash.cat.blank.check', 'dash.cat.blank.buildTitle', 'dash.cat.blank.buildText'];
  for (const id of ['dc', 'auth', 'tmdb', 'channels']) keys.push(`dash.setup.${id}`);
  for (const s of ['ok', 'bad', 'wait', 'opt']) keys.push(`dash.setup.st.${s}`);
  for (const h of ['dcUnset', 'dcDown', 'authBad', 'tmdbOff', 'chNone', 'chWait']) keys.push(`dash.setup.hint.${h}`);
  for (const id of TIPS) for (const f of ['title', 'text', 'go']) keys.push(`dash.tips.${id}.${f}`);
  for (const k of keys) assert.equal(typeof get(k), 'string', k);
});

test('tips strip stays lazy: Dashboard imports Tips.svelte only dynamically', () => {
  const src = readFileSync(new URL('./Dashboard.svelte', import.meta.url), 'utf8');
  assert.ok(src.includes("import('./Tips.svelte')"));
  assert.ok(!/import\s+\w+\s+from\s+'\.\/Tips\.svelte'/.test(src));
  const app = readFileSync(new URL('./App.svelte', import.meta.url), 'utf8');
  assert.ok(!app.includes('Tips.svelte') && !app.includes('setup.js')); // nothing in the main bundle
});
