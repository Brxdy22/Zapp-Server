// Phase 2 chunk B: App.svelte routes (approute.js), TV rail (5 items + Recordings when used), kid filter,
// lazy Guide / Player / TvHome wiring (source-level for App.svelte: Svelte files are not importable here).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { parseRoute, guardRoute, bootStack, railOf, PAGES, TV_RAIL } from './approute.js';

const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');
const app = src('./App.svelte');
const NAV = PAGES.map((id) => ({ id, key: id }));
const ids = (l) => l.map((n) => n.id);
const P = (h, tv) => parseRoute(h, tv);

test('routes: live, guide bookmark, full-screen deep link', () => {
  assert.deepEqual(P('#/live'), { r: { page: 'live', arg: null }, to: null });
  assert.deepEqual(P('#/live/12'), { r: { page: 'live', arg: 12 }, to: null });
  assert.deepEqual(P('#/live/12/full'), { r: { page: 'live', arg: 12, full: true }, to: '#/live/12' });
  assert.deepEqual(P('#/live/12/full', true), { r: { page: 'live', arg: 12, full: true }, to: '#/live/12' });
  assert.deepEqual(P('#/guide/7'), { r: { page: 'live', arg: 7 }, to: '#/live/7' });
  assert.deepEqual(P('#/guide'), { r: { page: 'live', arg: null }, to: '#/live' });
});

test('routes: vod, old movie links, collection, pair', () => {
  assert.deepEqual(P('#/vod/movie/5'), { r: { page: 'vod', kind: 'movie', arg: 5, play: false }, to: null });
  assert.deepEqual(P('#/vod/movie/5/play'), { r: { page: 'vod', kind: 'movie', arg: 5, play: true }, to: null });
  assert.deepEqual(P('#/vod/series/9'), { r: { page: 'vod', kind: 'series', arg: 9, play: false }, to: null });
  assert.deepEqual(P('#/vod/episode/3'), { r: { page: 'vod', kind: 'episode', arg: 3, play: true }, to: '#/vod/episode/3/play' });
  assert.deepEqual(P('#/vod/rec/4/play'), { r: { page: 'vod', kind: 'rec', arg: 4, play: true }, to: null });
  assert.deepEqual(P('#/vod/person/77'), { r: { page: 'vod', kind: 'person', arg: 77, play: false }, to: null });
  assert.deepEqual(P('#/vod/bogus/1'), { r: { page: 'movies', arg: null }, to: null });
  assert.deepEqual(P('#/movies/42'), { r: { page: 'vod', kind: 'movie', arg: 42, play: true }, to: '#/vod/movie/42/play' });
  assert.equal(P('#/collection/abc?n=X').r.page, 'collection');
  assert.deepEqual(P('#/pair?code=AB12CD'), { r: { page: 'pair', arg: null, code: 'AB12CD' }, to: null });
});

test('routes: rail pages, my zapp rows, recordings, series, unknown', () => {
  assert.deepEqual(P('#/series'), { r: { page: 'series', arg: null }, to: null });
  assert.deepEqual(P('#/series?g=x'), { r: { page: 'series', arg: null }, to: null });
  assert.deepEqual(P('#/movies'), { r: { page: 'movies', arg: null }, to: null });
  assert.deepEqual(P('#/recordings', true), { r: { page: 'recordings', arg: null }, to: null });
  assert.deepEqual(P('#/myzapp', true), { r: { page: 'myzapp', arg: null, row: '' }, to: null });
  assert.deepEqual(P('#/myzapp/later'), { r: { page: 'myzapp', arg: null, row: 'later' }, to: null });
  assert.deepEqual(P('#/favourites'), { r: { page: 'myzapp', arg: null }, to: '#/myzapp' });
  assert.deepEqual(P('#/settings'), { r: { page: 'settings', arg: null }, to: null });
  for (const h of ['', '#', '#/', '#/nope', null]) assert.equal(P(h).r.page, 'dashboard', String(h));
});

test('routes: dashboard tabs on web, every dashboard link is plain Home on TV', () => {
  assert.deepEqual(P('#/dashboard/server'), { r: { page: 'dashboard', arg: null, tab: 'server', svc: null, all: null }, to: null });
  assert.deepEqual(P('#/dashboard/svc/Net%20X/all/new').r, { page: 'dashboard', arg: null, tab: 'catalog', svc: 'Net X', all: 'new' });
  assert.equal(P('#/dashboard/svc/%E0').r.svc, null); // bad escape: no crash
  const home = { page: 'dashboard', arg: null, tab: 'catalog', svc: null, all: null };
  assert.deepEqual(P('#/dashboard/server', true), { r: home, to: '#/dashboard' });
  assert.deepEqual(P('#/dashboard/svc/X/all/pop', true), { r: home, to: '#/dashboard' });
  assert.deepEqual(P('#/dashboard', true), { r: home, to: null });
  assert.deepEqual(P('', true), { r: { page: 'dashboard', arg: null }, to: null });
});

test('kid guard: own pages and recordings only, else Live', () => {
  const kid = ['live', 'movies', 'myzapp', 'vod', 'collection', 'recordings'];
  assert.deepEqual(guardRoute(P('#/dashboard').r, kid), { r: { page: 'live', arg: null }, to: '#/live' });
  assert.deepEqual(guardRoute(P('#/settings').r, kid).to, '#/live');
  assert.equal(guardRoute(P('#/live/3/full').r, kid).to, null);
  assert.equal(guardRoute(P('#/vod/rec/4/play').r, ['live']).to, null); // server plays kid OK rows only
  assert.equal(guardRoute(P('#/settings').r, null).to, null);
});

test('1.2.0.1 TV kid: Home is a kid page (rows kid-capped), the guard and the boot stack land there', () => {
  const kid = ['dashboard', 'live', 'movies', 'myzapp', 'vod', 'collection', 'recordings'];
  const home = { page: 'dashboard', arg: null, tab: 'catalog', svc: null, all: null };
  assert.equal(guardRoute(P('', true).r, kid).to, null); // TV start: Home
  assert.equal(guardRoute(P('#/dashboard', true).r, kid).to, null);
  assert.deepEqual(guardRoute(P('#/settings', true).r, kid), { r: home, to: '#/dashboard' });
  assert.deepEqual(guardRoute(P('#/series', true).r, kid).to, '#/dashboard'); // no series cap
  const x = P('#/live/12/full', true);
  assert.deepEqual(bootStack(x.r, x.to, kid), ['#/dashboard', '#/live/12']);
  assert.deepEqual(ids(railOf(NAV, { tv: true, kidPages: kid })), ['dashboard', 'live', 'movies']);
  assert.ok(!ids(railOf(NAV, { tv: true, kidPages: kid, recs: true })).includes('settings'));
  // App.svelte: TV kids only (the desktop kid keeps no Dashboard)
  assert.match(app, /const KIDPAGES = KID\s*\? \[\.\.\.\(TV \? \['dashboard'\] : \[\]\), 'live',/);
});

test('cold start into a full-screen deep link: Home goes under it (Back lands Home, not blank)', () => {
  const x = P('#/live/12/full', true);
  assert.deepEqual(bootStack(x.r, x.to, null), ['#/dashboard', '#/live/12']);
  assert.deepEqual(bootStack(x.r, x.to, ['live']), ['#/live', '#/live/12']); // kids have no Home
  const y = P('#/live/12', true);
  assert.equal(bootStack(y.r, y.to, null), null);
  // App.svelte: TV only, at start only, replace then push (no hashchange), route = that full route (fullSeen once)
  assert.match(app, /const bootList = TV && guardRoute\(boot0\.r, KIDPAGES\)\.to == null \? bootStack\(boot0\.r, boot0\.to, KIDPAGES\) : null;/);
  assert.match(app, /history\.replaceState\(null, '', bootList\[0\]\);\s*history\.pushState\(null, '', bootList\[1\]\);/);
  assert.match(app, /let route = \$state\(bootList \? \{ \.\.\.boot0\.r, from: bootList\[0\] \} : parse\(\)\);/);
});

test('TV rail: Home Live Movies Series Settings (5), Recordings as 6th only when one exists', () => {
  assert.deepEqual(TV_RAIL, ['dashboard', 'live', 'movies', 'series', 'recordings', 'settings']);
  assert.deepEqual(ids(railOf(NAV, { tv: true })), ['dashboard', 'live', 'movies', 'series', 'settings']);
  assert.deepEqual(ids(railOf(NAV, { tv: true, recs: true })), ['dashboard', 'live', 'movies', 'series', 'recordings', 'settings']);
  // desktop main profile: unchanged, every page (Recordings always)
  assert.deepEqual(ids(railOf(NAV)), PAGES);
});

test('kid filter: KIDPAGES still applies on TV, never Settings (Home only when KIDPAGES has it)', () => {
  const kid = ['live', 'movies', 'myzapp', 'vod', 'collection', 'recordings'];
  assert.deepEqual(ids(railOf(NAV, { tv: true, kidPages: kid })), ['live', 'movies']);
  assert.deepEqual(ids(railOf(NAV, { tv: true, kidPages: kid, recs: true })), ['live', 'movies', 'recordings']);
  assert.deepEqual(ids(railOf(NAV, { tv: true, kidPages: ['live', 'recordings'] })), ['live']);
  assert.deepEqual(ids(railOf(NAV, { kidPages: kid })), ['live', 'movies', 'myzapp']); // web kid
  for (const o of [{ tv: true, kidPages: kid, recs: true }, { kidPages: kid, recs: true }]) assert.ok(!ids(railOf(NAV, o)).includes('settings'));
});

test('App.svelte: TV rail wiring, desktop NAV kept, Home label + icon', () => {
  assert.match(app, /const NAV_TV = TV \? railOf\(NAV\.map\(\(n\) => \(n\.id === 'dashboard' \? \{ \.\.\.n, key: 'home', d: HOME_D \} : n\)\), \{ tv: true, recs: true \}\) : null;/);
  assert.match(app, /NAV_TV\s*\? railOf\(NAV_TV, \{ tv: true, kidPages: KIDPAGES, recs: kidRecs \}\)/);
  assert.match(app, /: KIDPAGES\s*\? NAV\.filter\(\(n\) => KIDPAGES\.includes\(n\.id\) && \(n\.id !== 'recordings' \|\| kidRecs\)\)\s*: NAV,/);
  assert.ok(JSON.parse(src('./locales/en.json')).app.nav.home, 'en.json app.nav.home (TV rail Home label)');
});

test('App.svelte: recordings check = one list read, DVR change refresh at most once a minute, one timer', () => {
  assert.equal((app.match(/fetch\('\/api\/dvr\/recordings'\)/g) || []).length, 1);
  assert.match(app, /if \(KID \|\| TV\) \{/);
  assert.match(app, /if \(!KID\) void DV\.ver;/); // kids: once (no DVR marks for them)
  assert.match(app, /if \(!recT && !\(KID && recAt\)\) recT = setTimeout\(recCheck, recAt \? Math\.max\(2000, recAt \+ 60000 - Date\.now\(\)\) : 2000\);/);
  assert.match(app, /\$effect\(\(\) => \(\) => clearTimeout\(recT\)\);/);
});

test('App.svelte: Guide / Player / TvHome are lazy chunks, preloaded on a #/live start', () => {
  assert.doesNotMatch(app, /import \w+ from '\.\/(Guide|Player|TvHome)\.svelte'/);
  assert.match(app, /import\('\.\/Guide\.svelte'\)/);
  assert.match(app, /import\('\.\/Player\.svelte'\)/);
  assert.match(app, /\{:else if route\.page === 'dashboard' && TV\}[\s\S]*?lazy\(import\('\.\/TvHome\.svelte'\)/);
  assert.match(app, /if \(LIVE\.test\(location\.hash\)\) \(loadPlayer\(\), loadGuide\(\)\);/);
  const LIVE = /^#\/?live(\/|$|\?)/;
  for (const h of ['#/live', '#/live/12/full', '#live/3', '#/live?x']) assert.ok(LIVE.test(h), h);
  for (const h of ['#/lives', '#/dashboard', '']) assert.ok(!LIVE.test(h), h);
  // guide waits for the mounted player (its route effect plays at once), player mounts once and stays
  assert.match(app, /\{#if plReady\}\s*\{#await loadGuide\(\) then G\}<G\.default channelId=\{route\.arg\} full=\{route\.full \? route : null\} \/>\{\/await\}/);
  assert.match(app, /\{#if PlayerC\}<PlayerC \/>\{\/if\}/);
  // failed chunk loads are retried on the next try, idle mount timers are cleaned
  assert.match(app, /\.catch\(\(e\) => \(\(guideP = null\), Promise\.reject\(e\)\)\)/);
  assert.match(app, /\(\) => \(playerP = null\)/);
  assert.match(app, /return \(\) => \(clearTimeout\(t\), i && window\.cancelIdleCallback\?\.\(i\)\);/);
});
