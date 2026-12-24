// node --test frontend/src/tvnav-core.test.js
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { fireTV, chMode } from './tv.js';
import { pick, fieldLeaves, isRoot, autoZoom, zoomOf, okKeys, holdKind, HOLD_HREF, pickLine, backItems, dblBack, entryOf, dblPage, selRows, selStep, numKey, numPush, numFind, homeVert, homeEntry, homeSide, homeBack, rowScroll, winRestore, HOME_HERO } from './tvnav-core.js';
import { rowStep } from './rowstep.js';

const R = (left, top, w = 100, h = 60) => ({ left, top, right: left + w, bottom: top + h });

// 3 x 3 grid of 100 x 60 tiles, 20 px gaps; rail item at the far left
const grid = [];
for (let r = 0; r < 3; r++) for (let c = 0; c < 3; c++) grid.push(R(120 + c * 120, r * 80));

test('grid: next tile in each direction', () => {
  const mid = grid[4];
  assert.equal(pick(mid, grid, 'right'), 5);
  assert.equal(pick(mid, grid, 'left'), 3);
  assert.equal(pick(mid, grid, 'down'), 7);
  assert.equal(pick(mid, grid, 'up'), 1);
});

test('edges: nothing past them', () => {
  assert.equal(pick(grid[2], grid, 'right'), -1);
  assert.equal(pick(grid[6], grid, 'down'), -1);
  assert.equal(pick(grid[0], grid, 'up'), -1);
});

test('same row wins over a closer diagonal one', () => {
  const from = R(0, 100);
  const cands = [R(110, 170), R(400, 100)]; // diagonal close, same row far
  assert.equal(pick(from, cands, 'right'), 1);
});

test('loose: diagonal only when nothing is in line; strict gives -1', () => {
  const from = R(0, 300);
  const cands = [R(150, 0)];
  assert.equal(pick(from, cands, 'right'), 0);
  assert.equal(pick(from, cands, 'right', false), -1);
});

test('left from content reaches the rail even when rail items are higher up', () => {
  const rail = [R(0, 0, 80, 50), R(0, 60, 80, 50)];
  const from = R(120, 400);
  assert.equal(pick(from, rail, 'left'), 1); // nearest one
});

test('down picks the nearest row, then the best aligned tile', () => {
  const from = R(240, 0);
  const cands = [R(120, 80), R(250, 80), R(250, 160)];
  assert.equal(pick(from, cands, 'down'), 1);
});

test('a container around the focused one and a lifted neighbour', () => {
  const from = R(100, 100);
  const box = R(0, 0, 400, 400); // contains from: never picked
  const lifted = { left: 195, top: 97, right: 302, bottom: 163 }; // overlaps a bit (scale 1.05)
  assert.equal(pick(from, [box, lifted], 'right'), 1);
  assert.equal(pick(from, [box], 'down'), -1);
});

test('field caret rule', () => {
  assert.equal(fieldLeaves('ArrowDown', 'INPUT', 'text', 2, 2, 5), true);
  assert.equal(fieldLeaves('ArrowLeft', 'INPUT', 'text', 2, 2, 5), false);
  assert.equal(fieldLeaves('ArrowLeft', 'INPUT', 'text', 0, 0, 5), true);
  assert.equal(fieldLeaves('ArrowRight', 'INPUT', 'search', 5, 5, 5), true);
  assert.equal(fieldLeaves('ArrowRight', 'INPUT', 'text', 0, 5, 5), false); // selection
  assert.equal(fieldLeaves('ArrowLeft', 'INPUT', 'checkbox', null, null, 0), true);
  assert.equal(fieldLeaves('ArrowLeft', 'INPUT', 'range', null, null, 0), false);
  assert.equal(fieldLeaves('ArrowUp', 'INPUT', 'range', null, null, 0), true);
  assert.equal(fieldLeaves('ArrowLeft', 'INPUT', 'number', null, null, 0), false);
  assert.equal(fieldLeaves('ArrowDown', 'INPUT', 'number', null, null, 0), true);
  assert.equal(fieldLeaves('ArrowDown', 'TEXTAREA', '', 1, 1, 9), false);
  assert.equal(fieldLeaves('ArrowDown', 'TEXTAREA', '', 9, 9, 9), true);
  assert.equal(fieldLeaves('ArrowLeft', 'SELECT', '', null, null, 0), true);
});

test('root pages', () => {
  for (const h of ['', '#/', '#/dashboard', '#/live', '#/movies?g=1', '#/series', '#/myzapp', '#/settings', '#/live/', '#/live/12'])
    assert.equal(isRoot(h), true, h);
  for (const h of ['#/live/x', '#/vod/movie/3', '#/dashboard/server', '#/myzapp/later', '#/pair'])
    assert.equal(isRoot(h), false, h);
});

test('zoom: auto from width, override 0.5-3 only', () => {
  assert.equal(autoZoom(960), 0.75);
  assert.equal(autoZoom(1280), 1);
  assert.equal(autoZoom(1440), 1.13);
  assert.equal(autoZoom(400), 0.5);
  assert.equal(autoZoom(1920), 1.5);
  assert.equal(autoZoom(3840), 2);
  assert.equal(zoomOf('1.25', 960), 1.25);
  assert.equal(zoomOf('9', 1920), 1.5);
  assert.equal(zoomOf('abc', 1920), 1.5);
  assert.equal(zoomOf(null, 960), 0.75);
  assert.equal(zoomOf('', 960), 0.75);
  assert.equal(zoomOf('1', 960), 1);
});

test('index.html inline zoom matches autoZoom', () => {
  const html = readFileSync(new URL('../index.html', import.meta.url), 'utf8');
  assert.match(html, /Math\.min\(2, Math\.max\(0\.5, Math\.round\(innerWidth \/ 12\.8\) \/ 100\)\)/);
  assert.match(html, /ZappTV\\\//);
});

test('index.html inline text size map matches tv.js TVTEXT', async () => {
  const html = readFileSync(new URL('../index.html', import.meta.url), 'utf8');
  const { TVTEXT, tvText } = await import('./tv.js');
  const m = html.match(/f = (\{[^}]*\})\[localStorage\.getItem\('zapp\.tvtext'\)\]/);
  assert.ok(m);
  assert.deepEqual(Function(`return ${m[1]}`)(), TVTEXT);
  assert.match(html, new RegExp(`\\(f \\|\\| ${TVTEXT.m}\\)`));
  assert.equal(tvText('l'), 19);
  assert.equal(tvText('bogus'), TVTEXT.m);
});

test('desktop bundle: TV code only behind dynamic import()', () => {
  const dir = new URL('.', import.meta.url);
  for (const f of readdirSync(dir)) {
    if (!/\.(svelte|js)$/.test(f) || f.endsWith('.test.js') || /^(tv(nav|keys|num)|selmenu)\./.test(f)) continue; // TV chunks themselves
    const src = readFileSync(new URL(f, dir), 'utf8');
    assert.doesNotMatch(src, /^\s*import\s[^(]*['"]\.\/(tvnav|tvnav-core|tvkeys|tvnum|selmenu)\.js['"]/m, f);
    assert.doesNotMatch(src, /^\s*import\s+['"]\.\/tv\.css['"]/m, f);
  }
});

test('okKeys: one OK = one action, long press on a hold target', () => {
  let timers = [];
  const set = (fn) => (timers.push(fn), timers.length);
  const clear = (i) => i && (timers[i - 1] = null);
  const held = [];
  const k = okKeys({ set, clear, onHold: (el) => held.push(el) });
  const card = { id: 'card' };
  // short press on a hold target: owned, click on keyup, no hold
  assert.equal(k.down(card, 0), 'own');
  assert.deepEqual(k.up(), { act: 'click', el: card });
  assert.deepEqual(held, []);
  // held: the timer fires once, the repeats and the keyup are swallowed
  assert.equal(k.down(card, 1000), 'own');
  timers.at(-1)();
  assert.deepEqual(held, [card]);
  assert.equal(k.down(card, 1500), 'swallow');
  assert.equal(k.down(card, 1550), 'swallow');
  assert.equal(held.length, 1);
  assert.equal(k.up().act, 'swallow');
  // Sony / adb long press: keydown, keydown (no repeat flag), keyup within ms: the repeat fires the hold
  assert.equal(k.down(card, 5000), 'own');
  assert.equal(k.down(card, 5004), 'swallow');
  assert.equal(held.length, 2);
  assert.equal(k.up().act, 'swallow');
  // plain button: native OK, but a held OK fires it only once (the repeats are swallowed)
  assert.equal(k.down(null, 9000), 'pass');
  assert.equal(k.down(null, 9500), 'swallow');
  assert.equal(k.down(null, 9550), 'swallow');
  assert.equal(k.up().act, 'pass');
  assert.equal(k.down(null, 9700), 'pass');
  k.up();
  // a keyup that never came: forgiven after a quiet second
  assert.equal(k.down(null, 20000), 'pass');
  assert.equal(k.down(null, 22000), 'pass');
  k.reset();
  assert.equal(held.length, 2);
});

test('holdKind: data-hold, title and channel links', () => {
  const el = (tagName, at) => ({ tagName, getAttribute: (n) => (n in at ? at[n] : null) });
  assert.equal(holdKind(null), null);
  assert.equal(holdKind(el('DIV', { 'data-hold': 'ok' })), 'ok');
  assert.equal(holdKind(el('A', { 'data-hold': '', href: '#/x' })), 'click');
  assert.equal(holdKind(el('A', { href: '#/vod/movie/12' })), 'click');
  assert.equal(holdKind(el('A', { href: '#/vod/series/7' })), 'click');
  assert.equal(holdKind(el('A', { href: '#/live/3' })), 'click');
  assert.equal(holdKind(el('A', { href: '#/vod/movie/12/play' })), null);
  assert.equal(holdKind(el('A', { href: '#/vod/person/5' })), null);
  assert.equal(holdKind(el('BUTTON', { href: '#/vod/movie/12' })), null);
  assert.deepEqual([...'#/vod/series/7'.match(HOLD_HREF)].slice(1), ['series', undefined, '7']);
  assert.deepEqual([...'#/live/3'.match(HOLD_HREF)].slice(1), [undefined, 'live', '3']);
});

test('pickLine: Down takes the next line, nearest sideways (Settings rows)', () => {
  const R = (l, t, w = 40, h = 24) => ({ left: l, top: t, right: l + w, bottom: t + h });
  const auto = R(436, 1263, 62, 23);
  const cands = [R(639, 1324, 65, 25), R(494, 1421, 21, 21), R(498, 1263, 44, 23), R(100, 1200)];
  assert.equal(pickLine(auto, cands, 'down'), 0); // Sync now, not the far swatch under it
  const off = R(671, 1263, 32, 23);
  assert.equal(pickLine(R(639, 1324, 65, 25), [auto, off, R(498, 1263, 44, 23), R(494, 1421, 21, 21)], 'up'), 1); // nearest in the row above
  // a line of mixed heights (toggle 18 px next to a 25 px button) is one line
  assert.equal(pickLine(R(600, 100, 60, 24), [R(100, 140, 200, 18), R(620, 136, 60, 25), R(600, 300)], 'down'), 1);
  assert.equal(pickLine(R(0, 0), [R(0, -50)], 'down'), -1);
  assert.equal(pickLine(R(0, 0), [R(0, 50)], 'left'), -1);
});

test('backItems: hold-Back menu, Exit only with the APK bridge, Dashboard only off the Dashboard', () => {
  assert.deepEqual(backItems('#/live', true), ['exit', 'reload', 'dash', 'cancel']);
  assert.deepEqual(backItems('#/dashboard', true), ['exit', 'reload', 'cancel']);
  assert.deepEqual(backItems('#/dashboard/server', true), ['exit', 'reload', 'cancel']);
  assert.deepEqual(backItems('', true), ['exit', 'reload', 'cancel']);
  assert.deepEqual(backItems(undefined, false), ['reload', 'cancel']);
  assert.deepEqual(backItems('#/vod/movie/12?x=1', false), ['reload', 'dash', 'cancel']);
  // APK 0.6.0+: "TV app settings" under Exit; never without the bridge
  assert.deepEqual(backItems('#/live', true, true), ['exit', 'tvapp', 'reload', 'dash', 'cancel']);
  assert.deepEqual(backItems('#/dashboard', true, true), ['exit', 'tvapp', 'reload', 'cancel']);
  assert.deepEqual(backItems('#/live', false, true), ['reload', 'dash', 'cancel']);
});

test('dblBack: second plain Back within 350 ms jumps; repeats, slow taps and busy states do not', () => {
  const d = dblBack();
  assert.equal(d.tap(1000, true), false); // first: normal step
  assert.equal(d.tap(1200, true), true); // double tap
  assert.equal(d.tap(1300, true), false); // a third starts over
  assert.equal(d.tap(1700, true), false); // too slow (400 ms): normal step, new first
  assert.equal(d.tap(1900, false), false); // busy (menu, player): normal step
  assert.equal(d.tap(2000, true), false); // first after busy
  assert.equal(d.tap(2030, true), false); // 30 ms: key repeat
  assert.equal(d.tap(2200, true), true); // 170 ms after the repeat
  const e = dblBack();
  assert.equal(e.tap(0, true), false); // time 0 counts as no first tap (back() passes 1 at least)
  assert.equal(e.tap(100, true), false);
  assert.equal(e.tap(300, true), true);
  assert.equal(e.tap(5000, false), false);
  assert.equal(e.tap(5100, true), false); // first was busy
});

test('entryOf: data-nav-first spot first, then the first content box with a usable item, else null', () => {
  const ok = (el) => el.ok;
  const a = { n: 'play', ok: false },
    b = { n: 'tile1', ok: true },
    c = { n: 'tile2', ok: true },
    v = { n: 'viewall', ok: false };
  assert.equal(entryOf([[{ n: 'grid', ok: true }], [b]], ok).n, 'grid'); // Guide grid / Title Play
  assert.equal(entryOf([[a], [v, b, c]], ok).n, 'tile1'); // disabled Play, View all skipped
  assert.equal(entryOf([[], [], [c]], ok).n, 'tile2'); // empty first box: next box
  assert.equal(entryOf([[], [a, v]], ok), null); // nothing usable: caller falls back
  assert.equal(entryOf([], ok), null);
  let seen = 0;
  const lazy = function* () { seen++; yield [b]; seen++; yield [c]; };
  assert.equal(entryOf(lazy(), ok).n, 'tile1');
  assert.equal(seen, 1); // later boxes are not queried
});

test('selRows / selStep: group headers, disabled options, selected mark, wrap', () => {
  const opts = [
    { label: 'Auto', value: '', group: null },
    { label: 'A', value: 'a', group: 'G1' },
    { label: 'B', value: 'b', group: 'G1', disabled: true },
    { label: 'C', value: 'c', group: 'G2' },
  ];
  const { rows, at } = selRows(opts, 3);
  assert.deepEqual(rows.map((r) => r.g ?? r.label), ['Auto', 'G1', 'A', 'B', 'G2', 'C']);
  assert.equal(at, 5);
  assert.equal(rows[5].on, true);
  assert.equal(rows[0].on, false);
  assert.equal(selStep(rows, 5, 1), 0); // wrap down past the end
  assert.equal(selStep(rows, 0, -1), 5); // wrap up
  assert.equal(selStep(rows, 2, 1), 5); // skips disabled B and the G2 header
  assert.equal(selStep(rows, 5, -1), 2);
  assert.equal(selRows(opts, 2).at, 0); // selected is disabled: first enabled
  assert.equal(selRows(opts, -1).at, 0); // nothing selected
  const none = selRows([{ label: 'x', value: 'x', disabled: true }], 0);
  assert.equal(none.at, -1);
  assert.equal(selStep(none.rows, 0, 1), -1);
  assert.equal(selStep([], 0, 1), -1);
});

test('chMode: stored choice wins, else D-pad on Fire TV (no CH keys) and CH+/- only elsewhere', () => {
  const fire = 'Mozilla/5.0 (Linux; Android 9; AFTMM Build/PS7633; wv) AppleWebKit/537.36 Chrome/118.0 Mobile Safari/537.36 ZappTV/0.3.1';
  const sony = 'Mozilla/5.0 (Linux; Android 12; BRAVIA 4K VH2 Build/STT1.211025.001; wv) AppleWebKit/537.36 Chrome/157.0 Safari/537.36 ZappTV/0.3.1';
  const onn = 'Mozilla/5.0 (Linux; Android 12; onn. 4K Streaming Box Build/SGZ1; wv) Chrome/130.0 Safari/537.36 ZappTV/0.3.1';
  assert.equal(fireTV(fire), true);
  assert.equal(fireTV('Mozilla/5.0 (Linux; Android 11; AFTKA) Fire TV'), true);
  assert.equal(fireTV(sony), false);
  assert.equal(fireTV(onn), false);
  assert.equal(fireTV('Mozilla/5.0 (Windows NT 10.0) Microsoft Edge Craft'), false);
  assert.equal(fireTV(undefined), false);
  assert.equal(chMode(null, fire), 'dpad');
  assert.equal(chMode('', fire), 'dpad');
  assert.equal(chMode(null, sony), 'ch');
  assert.equal(chMode('ch', fire), 'ch'); // user choice wins
  assert.equal(chMode('dpad', sony), 'dpad');
  assert.equal(chMode('junk', onn), 'ch');
});

test('dblPage: a double tap after a history step jumps on the page the user was on', () => {
  assert.equal(dblPage(null, '#/myzapp', 1000), 'here'); // first Back stayed (rail, menu)
  assert.equal(dblPage({ hash: '#/settings', at: 900 }, '#/myzapp', 1100), 'forward'); // APK stepped back already
  assert.equal(dblPage({ hash: '#/settings', at: 900 }, '#/settings', 1100), 'guard'); // step still on its way
  assert.equal(dblPage({ hash: '#/settings', at: 100 }, '#/myzapp', 1100), 'here'); // old step
});

test('channel number entry: digits, push, find', () => {
  assert.equal(numKey('7'), '7');
  assert.equal(numKey('a'), null);
  assert.equal(numKey('Enter'), null);
  assert.equal(numKey(undefined), null);
  assert.equal(numPush('', '1'), '1');
  assert.equal(numPush('12345', '6'), '23456');
  const list = [{ id: 1, number: 7 }, { id: 2, number: '101' }, { id: 3, number: 101.5 }, { id: 4, number: null }, { id: 5, number: 2 }];
  assert.equal(numFind(list, '07').id, 1);
  assert.equal(numFind(list, '101').id, 2);
  assert.equal(numFind(list, '3'), null);
  assert.equal(numFind(list, ''), null);
  assert.equal(numFind(null, '7'), null);
  assert.equal(numFind([{ id: 9, number: '' }], '0'), null);
});

test('rowStep: chips move inside the row, edges yield (Left at the first recent chip -> rail)', () => {
  assert.equal(rowStep('ArrowRight', 0, 3), 1);
  assert.equal(rowStep('ArrowLeft', 2, 3), 1);
  assert.equal(rowStep('ArrowLeft', 0, 3), -1); // not used: tvnav takes Left to the rail
  assert.equal(rowStep('ArrowRight', 2, 3), -1); // end of row: not used
  assert.equal(rowStep('Home', 2, 3), 0);
  assert.equal(rowStep('End', 0, 3), 2);
  assert.equal(rowStep('Home', 0, 3), -1);
  assert.equal(rowStep('ArrowUp', 1, 3), -1);
  assert.equal(rowStep('ArrowLeft', 0, 0), -1);
});

test('RecentRow uses rowStep (no preventDefault on a row edge)', () => {
  const src = readFileSync(new URL('./RecentRow.svelte', import.meta.url), 'utf8');
  assert.match(src, /rowStep\(/);
});

test('chip / tab rows carry data-nav-row (D-pad enters on the last / selected / first chip, tvnav rowEntry)', () => {
  const has = (f, re) => assert.match(readFileSync(new URL(f, import.meta.url), 'utf8'), re, f);
  has('./Guide.svelte', /class="chips" data-nav-row/);
  has('./Movies.svelte', /class="cats" data-nav-row/);
  has('./Dashboard.svelte', /class="tabs" data-nav-row/);
  has('./Dashboard.svelte', /class="subtabs" data-nav-row/);
  has('./tvnav.js', /go\(on \|\| rowEntry\(els\[i\], t, dir\)\)/);
});

test('Settings: every section sits in one of the 7 index groups, in order', () => {
  const src = readFileSync(new URL('./Settings.svelte', import.meta.url), 'utf8');
  const groups = [...src.matchAll(/data-grp="(\w+)"/g)].map((m) => m[1]);
  assert.deepEqual(groups, ['play', 'content', 'look', 'services', 'tvs', 'people', 'system']);
  assert.match(src, /const GROUPS = \['play', 'content', 'look', 'services', 'tvs', 'people', 'system'\];/);
  for (const g of groups) assert.ok(src.includes(`data-grp="${g}" id="set-${g}"`), `anchor set-${g}`);
  const markup = src.slice(src.indexOf('<div class="gbody">'), src.indexOf('<style>'));
  // each card in its group (the markup between this group's data-grp and the next one)
  const at = groups.map((g) => markup.indexOf(`data-grp="${g}"`));
  const part = (g) => { const i = groups.indexOf(g); return markup.slice(at[i], at[i + 1] ?? markup.length); };
  const IN = {
    play: ["settings.player.title", "settings.player.skipTitle", "tracks.button"],
    content: ['TvRowsSettings', 'HiddenSettings', 'ChanCollSettings', 'SmartSettings', 'SportsSettings'],
    look: ["settings.layout.title", '<C3Settings />'],
    services: ['TraktSettings', 'OSubsKey', 'ProviderOrder', 'EpgOffset', 'ChanProfile'],
    tvs: ['TvsSection', 'Devices', 'TvAppSettings', 'HelperSettings'],
    people: ['ProfilesSettings', '<AuthSettings />'],
    system: ['Reports.svelte', "settings.dsync.title", "settings.data.title", '<StateIO />'],
  };
  for (const [g, list] of Object.entries(IN)) for (const c of list) assert.ok(part(g).includes(c), `${c} in ${g}`);
  // only services and tvs may be empty: they hide with their index button (jump() never targets an empty group)
  assert.match(markup, /\{#if svcOn\}\s*<div class="grp" data-grp="services"/);
  assert.match(markup, /\{#if tvsOn\}\s*<div class="grp" data-grp="tvs"/);
  assert.match(src, /const tvsOn = \$derived\(!TV && !PR\.k\.kids\[PR\.active\] && shows\(who, 'devices'\)\);/);
  // 1.1.4-dev1: content and people can be empty on a TV too (web-only editors, profiles editor, Account)
  assert.match(src, /GROUPS\.filter\(\(g\) => \(g !== 'services' \|\| svcOn\) && \(g !== 'tvs' \|\| tvsOn\) && \(g !== 'content' \|\| contentOn\) && \(g !== 'people' \|\| peopleOn\)\)/);
  // the TV cards left people for good
  for (const c of ['Devices', 'TvAppSettings', 'HelperSettings']) assert.ok(!part('people').includes(c), `${c} not in people`);
  assert.match(src, /\{#each groups as g \(g\)\}<button/);
});

test('Settings: web groups autofit 1-2 balanced columns (CSS only), Playback split in 3 cards; TV stays one column', () => {
  const src = readFileSync(new URL('./Settings.svelte', import.meta.url), 'utf8');
  const css = src.slice(src.indexOf('<style>'));
  assert.match(css, /:global\(html:not\(\.tv\)\) \.cols \{\s*columns: 440px 2;/);
  assert.match(css, /\.cols:not\(:has\(> :global\(:nth-child\(2\)\)\)\) \{\s*columns: auto;/);
  assert.match(css, /\.cols > :global\(section\) \{\s*break-inside: avoid;/);
  assert.ok(!/html\.tv\)[^{]*\.cols/.test(css), 'no TV column rule');
  const play = src.slice(src.indexOf('data-grp="play"'), src.indexOf('data-grp="content"'));
  assert.equal((play.match(/<section>/g) || []).length, 3);
  for (const k of ["settings.player.skipBtn')", "skipAuto')", "'audioLang'", "'subSize'", "'trailers', 'trailersTv'"]) assert.ok(play.includes(k), k);
  const en = JSON.parse(readFileSync(new URL('./locales/en.json', import.meta.url), 'utf8'));
  assert.ok(en.settings.player.skipTitle && en.tracks.button);
});

test('Settings: every index group has its label in en.json (settings.groups.<g>)', () => {
  const src = readFileSync(new URL('./Settings.svelte', import.meta.url), 'utf8');
  const en = JSON.parse(readFileSync(new URL('./locales/en.json', import.meta.url), 'utf8'));
  const groups = [...src.matchAll(/data-grp="(\w+)"/g)].map((m) => m[1]);
  assert.ok(groups.length === 7);
  for (const g of groups) assert.ok(typeof en.settings.groups[g] === 'string' && en.settings.groups[g], g);
  assert.ok(en.settings.groups.aria);
});

// ---------- Phase 2 TV Home D-pad ----------
test('home: Up / Down between search and rows', () => {
  assert.equal(homeVert(-1, 3, 'down'), 0); // search -> first row
  assert.equal(homeVert(0, 3, 'up'), 'search'); // first row -> search
  assert.equal(homeVert(0, 3, 'down'), 1);
  assert.equal(homeVert(2, 3, 'up'), 1);
  assert.equal(homeVert(2, 3, 'down'), 'stay'); // last row: key used, nothing moves
  assert.equal(homeVert(-1, 3, 'up'), null); // search Up: normal move
  assert.equal(homeVert(-1, 0, 'down'), null); // no rows yet: normal move
  assert.equal(homeVert(1, 3, 'left'), null);
});

test('home: hero buttons sit between search and the rows (1.1.6)', () => {
  const H = HOME_HERO;
  assert.equal(homeVert(0, 3, 'up', true), 'hero'); // first row Up = hero buttons
  assert.equal(homeVert(H, 3, 'up', true), 'search'); // hero Up = search
  assert.equal(homeVert(-1, 3, 'down', true), 'hero'); // search Down = hero
  assert.equal(homeVert(H, 3, 'down', true), 0); // hero Down = first row
  assert.equal(homeVert(H, 0, 'down', true), 'stay'); // no rows: the key is used
  assert.equal(homeVert(H, 3, 'left', true), null);
  assert.equal(homeVert(1, 3, 'up', true), 0); // lower rows unchanged
  assert.equal(homeVert(-1, 3, 'up', true), null);
  assert.equal(homeBack(H), 'search');
  // hero buttons: Left / Right like a row (Left from the first = rail, Right at the end stays)
  assert.equal(homeSide(0, 2, 'right'), 1);
  assert.equal(homeSide(1, 2, 'right'), 'stay');
  assert.equal(homeSide(0, 2, 'left'), null);
});

test('home: row entry with column memory, clamped to the rendered window', () => {
  assert.equal(homeEntry(4, 8), 4);
  assert.equal(homeEntry(11, 8), 7); // remembered past the window: last rendered
  assert.equal(homeEntry(0, 8, [10, 20], 500), 0); // memory beats geometry
  assert.equal(homeEntry(null, 8), 0); // no memory, no x (Down from search): first
  assert.equal(homeEntry(null, 0), -1);
  // no memory: nearest centre to x among on-screen cards, then any
  const cs = [-200, -50, 100, 250, 400, 550];
  assert.equal(homeEntry(null, 6, cs, 260, 0, 600), 3);
  assert.equal(homeEntry(null, 6, cs, -60, 0, 600), 2); // -50 is off screen: nearest on screen wins
  assert.equal(homeEntry(null, 6, cs, 300, 1000, 2000), 3); // nothing on screen: nearest of all
  assert.equal(homeEntry(null, 3, cs, 540, 0, 600), 2); // only n rendered count
});

test('home: Left / Right inside a row', () => {
  assert.equal(homeSide(0, 8, 'right'), 1);
  assert.equal(homeSide(7, 8, 'right'), 'stay');
  assert.equal(homeSide(3, 8, 'left'), 2);
  assert.equal(homeSide(0, 8, 'left'), null); // rail via the normal move
  assert.equal(homeSide(2, 8, 'up'), null);
});

test('home: Back = lower row -> first row -> search -> rail', () => {
  assert.equal(homeBack(3), 0);
  assert.equal(homeBack(1), 0);
  assert.equal(homeBack(0), 'search');
  assert.equal(homeBack(-1), null);
});

test('home: row scroll keeps the card in its box with a neighbour peeking', () => {
  const b = { left: 0, right: 1000 };
  assert.equal(rowScroll({ left: 300, right: 400 }, b), 0);
  assert.equal(rowScroll({ left: 900, right: 1000 }, b), 60); // right edge: 0.6 card of room
  assert.equal(rowScroll({ left: 20, right: 120 }, b), -40);
  assert.equal(rowScroll({ left: 1200, right: 1300 }, b), 360); // off screen right
  // wide card in a narrow box: pad capped by the spare room
  assert.equal(rowScroll({ left: 0, right: 300 }, { left: 0, right: 400 }), -50);
});

test('home: focus restore into a windowed row', () => {
  assert.equal(winRestore(3, 8, false), 3);
  assert.equal(winRestore(11, 8, false), 'want'); // ask the row to render it first
  assert.equal(winRestore(11, 8, true), 7); // still not there: last rendered
  assert.equal(winRestore(2, 0, true), -1);
});

const nav0 = () => readFileSync(new URL('./tvnav.js', import.meta.url), 'utf8');
test('home: TvHome keeps the DOM tvnav home* relies on', () => {
  const src = readFileSync(new URL('./TvHome.svelte', import.meta.url), 'utf8');
  assert.match(src, /<div class="tvhome"[^>]*data-nav-wait=\{d \? undefined : ''\}/);
  assert.match(src, /<section class="tvrow"/);
  assert.match(src, /class="sc"[^\n]*data-nav-win[^\n]*ontvwant=/);
  assert.match(src, /class="card lift"\s+href=\{c\.href\}\s+data-i=\{i\}/);
  assert.match(src, /<div class="srch"><CatSearch \/><\/div>/);
  // search first, then the hero (buttons a.hbtn), then the rows box
  const si = src.indexOf('<div class="srch">'),
    hi = src.indexOf('<section class="thero"'),
    ri = src.indexOf('<div class="rows" data-nav-list');
  assert.ok(si > 0 && hi > si && ri > hi);
  assert.match(src, /<a class="hbtn" href=\{h\.play\.href\}/);
  assert.match(src, /<a class="hbtn" href=\{h\.info\}/);
  assert.match(nav0(), /const HOME_HB = '\.tvhome \.thero a\.hbtn'/);
  // snappy: no autoplay video / trailer, no blur or filters, no will-change on Home
  assert.ok(!/<video|<iframe|trailer/i.test(src.slice(src.indexOf('</script>'))));
  assert.ok(!/filter\s*:|will-change|backdrop-filter|:has\(|\binset:|aspect-ratio|@container/.test(src.slice(src.indexOf('<style>')).replace(/\/\*[\s\S]*?\*\//g, '')));
  assert.match(src, /window\.zappTV\?\.pending\?\.\(\)/);
  const nav = readFileSync(new URL('./tvnav.js', import.meta.url), 'utf8');
  assert.match(nav, /pending: \(\) => pend/);
  assert.match(nav, /scope === document\.body && homeMove\(t, dir\)/);
});

test('home: the first card / hero focus lift fits the gutter (main clips at its left edge, by the rail)', () => {
  const src = readFileSync(new URL('./TvHome.svelte', import.meta.url), 'utf8');
  const st = src.slice(src.indexOf('<style>')).replace(/\/\*[\s\S]*?\*\//g, '');
  const rule = (sel) => st.match(new RegExp('\\n  ' + sel.replace(/\./g, '\\.') + ' \\{([^}]*)\\}'))?.[1] || '';
  const tvg = +rule('.tvhome').match(/--tvg: ([\d.]+)rem;/)?.[1];
  assert.ok(tvg > 0, '--tvg in rem (grows with the TV text size)');
  // the row scroller never reaches past main's 16 px padding (that part was cut, the ring + shadow with it)
  const sc = rule('.sc');
  assert.match(sc, /margin: 0 -16px;/);
  assert.match(sc, /padding: ([\d.]+)rem var\(--tvg\);/);
  assert.match(sc, /scroll-padding: 0 var\(--tvg\);/);
  assert.match(sc, /overflow-x: auto;/); // scrollLeft row scroll stays
  // hero text, row titles and the first card share the gutter
  assert.match(rule('.hx'), /left: var\(--tvg\);/);
  assert.match(rule('.tvrow h2'), /padding: 0 0 0 calc\(var\(--tvg\) - 16px\);/);
  // the lift's reach (tv.css): scale growth of the widest card + the shadow's sideways / top reach
  const css = readFileSync(new URL('./tv.css', import.meta.url), 'utf8');
  const lift = css.match(/html\.tv \.tvhome \.lift:focus-visible \.lift-art \{([^}]*)\}/)[1];
  const k = +lift.match(/transform: scale\(([\d.]+)\)/)[1];
  const [, oy, blur, spread] = lift.match(/0 ([\d.]+)rem ([\d.]+)rem (-?[\d.]+)rem rgba\(0, 0, 0/).map(Number);
  const edge = +lift.match(/0 0 0 (\d+)px rgba\(255/)[1];
  const wide = +rule('.wide .card').match(/width: ([\d.]+)rem/)[1];
  const tall = +rule('.art').match(/height: ([\d.]+)rem/)[1];
  const grow = (w) => (w * (k - 1)) / 2;
  const side = grow(wide) + Math.max((blur + spread) * k, (edge * k) / 12); // px edge at a 12 px rem floor
  assert.ok(side <= tvg, `side reach ${side}rem > gutter ${tvg}rem`);
  const padTop = +sc.match(/padding: ([\d.]+)rem/)[1];
  const top = grow(tall) + Math.max((blur + spread - oy) * k, (edge * k) / 12);
  assert.ok(top <= padTop, `top reach ${top}rem > row padding ${padTop}rem`);
  // hero buttons lift inside the hero (its clip is main's edge, the buttons start on the gutter); search pill:
  // its ring is its own border (no outside outline to cut)
  assert.match(css, /html\.tv \.tvhome \.thero \.hbtn:focus-visible \{[^}]*transform: scale\(1\.0\d\)/);
  assert.match(css, /html\.tv \.tvhome \.srch \.cs input:focus \{\s*outline: none;/);
});

test('tv.css: rail fits the screen height (one-line labels, height-driven padding, no clip)', () => {
  const css = readFileSync(new URL('./tv.css', import.meta.url), 'utf8');
  assert.match(css, /html\.tv \.app > nav a \{[^}]*padding-top: clamp\(3px, calc\(1\.3vh \/ var\(--tvzoom, 1\)\), 10px\)/);
  assert.match(css, /html\.tv \.app > nav a span \{\s*white-space: nowrap;/);
  const rail = css.slice(css.indexOf('html.tv .app > nav {'), css.indexOf('html.tv .app > nav .brand'));
  assert.ok(!/overflow\s*:/.test(rail), 'no overflow clip on the rail (profile menu)');
  assert.ok(!/:has\(|\binset:|aspect-ratio|@container/.test(rail));
});

test('dev146/1.3.3.1-dev2: TV day pills own row under categories; search Down enters categories', () => {
  const g = readFileSync(new URL('./Guide.svelte', import.meta.url), 'utf8');
  const f = g.slice(g.indexOf('<div class="filters">'));
  const filtersEnd = f.indexOf('</div>');
  assert.ok(!f.slice(0, filtersEnd).includes('@render days()'), 'days not inside .filters');
  assert.match(g, /\{#if TV\}\{@render days\(\)\}\{\/if\}/);
  assert.match(g, /TV && e\.key === 'ArrowDown' && \(chipsEl/);
  // 1.3.3.1-dev2: TV day pills render after the channel categories row
  assert.ok(g.indexOf('{#if TV}{@render days()}{/if}') > g.indexOf('<div class="chips" data-nav-row'), 'days under categories');
  assert.match(g, /class="days" data-nav-row bind:this=\{daysEl\}/);
});
