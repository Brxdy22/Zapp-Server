// dev140 "Live now + score chips" (web): chips from the sports store map, Live now view, sync poll '?sp=1' only
// while a sports surface is open, /api/sports/now only on a new 'sp' rev, follow alerts (never kids).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  chipText,
  chipOf,
  chipMap,
  liveList,
  liveCount,
  mergeFeeds,
  feedTag,
  matchup,
  scoreLine,
  spWant,
  spUrl,
  spOfStatus,
  ownPoll,
  alertsOn,
  alertDiff,
  evMap,
  nowInit,
  cleanFollow,
  toggleFollow,
  teamGroups,
  abbr,
  FOLLOW_MAX,
} from './sports-core.js';

const src = (f) => readFileSync(new URL(`./${f}`, import.meta.url), 'utf8');
const en = JSON.parse(src('locales/en.json'));

function mainGraph() {
  const imp = /import\s+(?:[^'"]*?from\s+)?['"]\.\/([^'"]+)['"]/g;
  const seen = new Set();
  const walk = (f) => {
    if (seen.has(f) || !/\.(svelte|js)$/.test(f)) return;
    seen.add(f);
    for (const m of src(f).matchAll(imp)) walk(m[1]);
  };
  walk('main.js');
  return seen;
}

const ev = (o) => ({ cid: 1, num: 801, name: 'ESPN+ 01', lg: 'NBA', a: 'Boston Celtics', h: 'New York Knicks', aa: 'BOS', ha: 'NYK', as: null, hs: null, st: 'pre', clk: '', t: 1000, close: false, fin: 0, late: false, ka: 'espn:nba:BOS', kh: 'espn:nba:NYK', ...o });

test('chip text from Ev: in / post with scores only, abbrevs, clock, Final', () => {
  assert.equal(chipText(ev({ st: 'in', as: 21, hs: 17, clk: 'Q3 4:12' })), 'BOS 21-17 NYK Q3 4:12');
  assert.equal(chipText(ev({ st: 'post', as: 99, hs: 101, clk: 'Final/OT' })), 'BOS 99-101 NYK Final/OT');
  assert.equal(chipText(ev({ st: 'post', as: 1, hs: 0, clk: '' }), 'Final'), 'BOS 1-0 NYK Final');
  assert.equal(chipText(ev({ st: 'in', as: 0, hs: 0, clk: '' })), 'BOS 0-0 NYK');
  assert.equal(chipText(ev({ st: 'in', as: 2, hs: 1, clk: "67'", aa: '', ha: '' })), "BOS 2-1 NEW 67'");
  assert.equal(chipText(ev({ st: 'pre', as: 0, hs: 0 })), '');
  assert.equal(chipText(ev({ st: 'in' })), ''); // no score data
  assert.equal(chipText(ev({ st: '', as: 1, hs: 2 })), '');
  assert.equal(chipText(null), '');
  assert.equal(abbr('', 'St. Louis Blues'), 'STL');
  assert.deepEqual(chipOf(ev({ st: 'in', as: 3, hs: 2, close: true, clk: 'P3' })), { txt: 'BOS 3-2 NYK P3', fin: false, close: true });
  assert.deepEqual(chipOf(ev({ st: 'post', as: 3, hs: 2, close: true, clk: 'Final' })), { txt: 'BOS 3-2 NYK Final', fin: true, close: false });
  const m = chipMap([ev({ cid: 5, st: 'in', as: 1, hs: 0, clk: 'H1' }), ev({ cid: 6, st: 'pre' }), ev({ cid: 7, st: 'post', as: 2, hs: 2, clk: 'Final' })]);
  assert.deepEqual(Object.keys(m).sort(), ['5', '7']);
  assert.ok(Object.isFrozen(m));
  assert.equal(m[7].fin, true);
});

test('Live now list: in (close first, then start), pre / unknown by start, finals last; filter; count', () => {
  const l = liveList([
    ev({ cid: 1, st: 'post', fin: 50 }),
    ev({ cid: 2, st: 'pre', t: 300 }),
    ev({ cid: 3, st: 'in', t: 200 }),
    ev({ cid: 4, st: 'in', t: 250, close: true }),
    ev({ cid: 5, st: '', t: 0 }),
    ev({ cid: 6, st: 'pre', t: 100 }),
    ev({ cid: 7, st: 'in', t: 100 }),
    ev({ cid: 8, st: 'post', fin: 90 }),
    ev({ cid: 9, st: 'weird' }),
    null,
  ]);
  assert.deepEqual(l.map((e) => e.cid), [4, 7, 3, 6, 2, 5, 8, 1]);
  assert.deepEqual(liveList([ev({ cid: 1, st: 'post' }), ev({ cid: 2, st: 'in' })], { finals: false }).map((e) => e.cid), [2]);
  assert.equal(liveCount([ev({ st: 'post' }), ev({ st: 'in', h: 'A' }), ev({ st: 'pre', h: 'B' }), ev({ st: '', h: 'C' })]), 3);
  assert.equal(liveCount([ev({ cid: 1 }), ev({ cid: 2 })]), 1); // two feeds of one game = 1
  const m = mergeFeeds([ev({ cid: 1 }), ev({ cid: 2 })]);
  assert.equal(m.length, 1);
  assert.deepEqual(m[0].fs.map((f) => f.cid), [1, 2]);
  assert.equal(liveCount(undefined), 0);
  assert.equal(matchup(ev()), 'Boston Celtics @ New York Knicks');
  assert.equal(matchup(ev({ a: '', h: '' })), 'ESPN+ 01'); // ok:false fallback: channel name
  assert.equal(scoreLine(ev({ st: 'in', as: 7, hs: 3 })), '7-3');
  assert.equal(scoreLine(ev({ st: 'pre', as: 0, hs: 0 })), '');
});

test('feedTag: Teamarr tag as named, untagged = National Feed (numbered from the 2nd)', () => {
  assert.equal(feedTag({ name: 'NBA | 2:00 PM CST WSH/BKN (Nets Feed)' }), '(Nets Feed)');
  assert.equal(feedTag({ name: 'NBA | GS/LAC (Warriors Feed)' }), '(Warriors Feed)');
  assert.equal(feedTag({ name: 'NFL | HOU/PHI (Spanish)' }), '(Spanish)');
  const nat = { name: 'NBA | GS/LAC', a: 'Golden State Warriors', h: 'LA Clippers' };
  const nat2 = { name: 'NBA | GS/LAC' };
  const tm = { name: 'NBA | GS/LAC (Clippers Feed)' };
  assert.equal(feedTag(nat, [tm, nat, nat2]), '(National Feed)');
  assert.equal(feedTag(nat2, [tm, nat, nat2]), '(National Feed 2)');
  assert.equal(feedTag({ name: 'NBA | Warriors stream', a: 'Golden State Warriors', h: 'LA Clippers' }), '(National Feed)');
  assert.equal(feedTag({ name: 'x ( )' }), '(National Feed)');
  assert.equal(feedTag({}), '(National Feed)');
});

test('sync URL gets sp=1 only while a surface is open (or alerts on) and the tab is visible', () => {
  assert.equal(spUrl(spWant({ open: 0 })), '/api/sync');
  assert.equal(spUrl(spWant({ open: 1 })), '/api/sync?sp=1');
  assert.equal(spUrl(spWant({ open: 2, visible: false })), '/api/sync');
  assert.equal(spUrl(spWant({ open: 0, alerts: true })), '/api/sync?sp=1');
  const d = src('data.svelte.js');
  assert.match(d, /fetch\(method === 'GET' \? spQuery\(\) : '\/api\/sync', \{ method \}\)/);
  assert.match(d, /if \(method === 'GET' \|\| st\.sp != null\) spSync\(st\.sp\);/);
  assert.match(d, /spMode\(S\.dw\.mode\);/);
  assert.equal((d.match(/\/api\/sports/g) || []).length, 0); // no sports request from the hot path
  const s = src('spstate.svelte.js');
  assert.match(s, /export const spQuery = \(\) => spUrl\(want\(\)\);/);
  assert.match(s, /spWant\(\{ open, alerts: alerts\(\), visible: visible\(\) \}\)/);
  // surfaces: guide, TV channel list, Live now view (refcount, closed on unmount)
  assert.match(src('Guide.svelte'), /\$effect\(\(\) => \{\s+if \(P\.full\) return void \(spLate = true\);\s+if \(!spLate\) return untrack\(spOpen\);[\s\S]*?setTimeout\(\(\) => \(close = spOpen\(\)\), 1500\);\s+return \(\) => \(clearTimeout\(t\), close\?\.\(\)\);/);
  assert.match(src('ChanList.svelte'), /const spOff = spOpen\(\);[\s\S]*?spOff\(\);/);
  assert.match(src('LiveNow.svelte'), /const off = spOpen\(\);[\s\S]*?return off;/);
});

test('no fetch without sp: absent sp clears, the lazy store loads only with sp + want; 304 keeps', () => {
  assert.equal(spOfStatus({}), null);
  assert.equal(spOfStatus({ sp: 'x' }), null);
  assert.equal(spOfStatus(null), null);
  assert.equal(spOfStatus({ sp: 7 }), 7);
  assert.equal(ownPoll({ want: true, has: false, mode: '5' }), false);
  assert.equal(ownPoll({ want: true, has: true, mode: 'auto' }), false);
  assert.equal(ownPoll({ want: false, has: true, mode: '15' }), false);
  assert.equal(ownPoll({ want: true, has: true, mode: '60' }), true);
  assert.equal(ownPoll({ want: true, has: true, mode: 'off' }), true);
  assert.deepEqual(nowInit(''), { cache: 'no-store', headers: {} });
  assert.deepEqual(nowInit('"sp3-1"'), { cache: 'no-store', headers: { 'If-None-Match': '"sp3-1"' } });
  const s = src('spstate.svelte.js');
  assert.match(s, /function pull\(force = false\) \{\s+if \(rev == null \|\| !want\(\)\) return;/);
  assert.match(s, /if \(v == null\) \{[\s\S]*?SP\.map = \{\};[\s\S]*?SP\.ev = \[\];/);
  assert.match(s, /pollT = on \? setInterval\(\(\) => visible\(\) && pull\(true\), POLL_MS\) : 0;/);
  assert.doesNotMatch(s, /fetch\(/); // the static part never fetches
  const m = src('sports.svelte.js');
  assert.match(m, /if \(!force && r === got\) return;/);
  assert.match(m, /if \(res\.status === 304\) got = r;/);
  assert.match(m, /if \(busy\) return void/);
  // lazy: sports.svelte.js / LiveNow / SportsSettings never in the main graph; spstate tiny static,
  // ScoreChip rides in the lazy Guide chunk (App import()s Guide)
  const g = mainGraph();
  assert.ok(g.has('spstate.svelte.js'));
  assert.match(src('App.svelte'), /import\('\.\/Guide\.svelte'\)/);
  assert.match(src('Guide.svelte'), /import ScoreChip from '\.\/ScoreChip\.svelte';/);
  for (const f of ['sports.svelte.js', 'LiveNow.svelte', 'SportsSettings.svelte']) assert.ok(!g.has(f), f);
});

test('chips: one map lookup per visible row, no timers / fetch in ScoreChip', () => {
  const g = src('Guide.svelte');
  assert.match(g, /\{@const sc = SP\.map\[row\.ch\.id\]\}/);
  assert.match(g, /\{#if sc && p\.s <= now && p\.e > now\}<small class="scw"><ScoreChip c=\{sc\} \/><\/small>/);
  assert.match(src('ChanList.svelte'), /\{@const sc = SP\.map\[r\.c\.id\]\}/);
  assert.doesNotMatch(src('ScoreChip.svelte'), /setInterval|setTimeout|fetch|\$effect/);
  // pill only while a game is on / starting (SP.n: 0 without sp, kid usually empty)
  assert.match(g, /\{#if SP\.n > 0\}/);
  assert.match(g, /lazy\(import\('\.\/LiveNow\.svelte'\), 'sports'\)/);
  assert.match(src('ChanList.svelte'), /SP\.n > 0 \? \[\{ id: LIVE, name: tt\('guide\.liveNow'\) \}, \.\.\.items0\] : items0/);
});

test('alert diff: first answer seeds, pre->in started, close late once, unfollowed / kid none', () => {
  const follow = ['espn:nba:BOS'];
  const seen = new Set();
  // seed: a game already close + late, and one pre
  const a0 = [ev({ cid: 1, st: 'in', late: true, close: true }), ev({ cid: 2, st: 'pre', ka: 'espn:nba:LAL', kh: 'espn:nba:BOS' })];
  assert.deepEqual(alertDiff(null, a0, follow, seen), []);
  assert.ok(seen.has('1:close')); // never toasts later either
  let prev = evMap(a0);
  const a1 = [ev({ cid: 1, st: 'in', late: true, close: true }), ev({ cid: 2, st: 'in', ka: 'espn:nba:LAL', kh: 'espn:nba:BOS' })];
  assert.deepEqual(alertDiff(prev, a1, follow, seen).map((x) => `${x.cid}:${x.kind}`), ['2:start']);
  prev = evMap(a1);
  assert.deepEqual(alertDiff(prev, a1, follow, seen), []); // same again: nothing
  const a2 = [ev({ cid: 2, st: 'in', late: true, close: true, ka: 'espn:nba:LAL', kh: 'espn:nba:BOS' })];
  assert.deepEqual(alertDiff(evMap(a1), a2, follow, seen).map((x) => `${x.cid}:${x.kind}`), ['2:close']);
  assert.deepEqual(alertDiff(evMap(a2), a2, follow, seen), []); // once per page life
  // not followed / late but not close / pre->post: nothing
  const s2 = new Set();
  const p3 = evMap([ev({ cid: 3, st: 'pre', ka: 'x:y:A', kh: 'x:y:B' }), ev({ cid: 4, st: 'in' }), ev({ cid: 5, st: 'pre' })]);
  const a3 = [ev({ cid: 3, st: 'in', ka: 'x:y:A', kh: 'x:y:B' }), ev({ cid: 4, st: 'in', late: true }), ev({ cid: 5, st: 'post' })];
  assert.deepEqual(alertDiff(p3, a3, follow, s2), []);
  // kid profile or empty follow list: never
  const pk = evMap([ev({ cid: 1, st: 'pre' })]);
  assert.deepEqual(alertDiff(pk, [ev({ cid: 1, st: 'in', late: true, close: true })], follow, new Set(), { kid: true }), []);
  assert.deepEqual(alertDiff(pk, [ev({ cid: 1, st: 'in' })], [], new Set()), []);
  assert.equal(alertsOn(follow, true), false);
  assert.equal(alertsOn([], false), false);
  assert.equal(alertsOn(undefined, false), false);
  assert.equal(alertsOn(follow, false), true);
});

test('kid profile: no Follow UI (Settings panel), no alerts (store checks kidOf)', () => {
  assert.match(src('Settings.svelte'), /\{#if !PR\.k\.kids\[PR\.active\]\}\{#await lazy\(import\('\.\/SportsSettings\.svelte'\), 'sports'\)/);
  assert.match(src('spstate.svelte.js'), /alertsOn\(PR\.prefs\?\.sportsFollow, !!kidOf\(\)\)/);
  assert.match(src('sports.svelte.js'), /alertDiff\(prev, ev, PR\.prefs\?\.sportsFollow, seen, \{ kid: !!kidOf\(\) \}\)/);
  // teams list only when the panel opens
  assert.match(src('SportsSettings.svelte'), /ontoggle=\{\(e\) => e\.currentTarget\.open && loadTeams\(\)\}/);
  assert.match(src('SportsSettings.svelte'), /putPref\('sportsFollow', toggleFollow\(follow, k, v\)\)/);
});

test('follow list: valid keys only, unique, max 50; teams grouped by league', () => {
  assert.deepEqual(cleanFollow(['espn:nba:BOS', 'espn:nba:BOS', 'bad', 7, 'espn:college-football:TA&M']), ['espn:nba:BOS', 'espn:college-football:TA&M']);
  assert.equal(cleanFollow(Array.from({ length: 70 }, (_, i) => `espn:nba:T${i}`)).length, FOLLOW_MAX);
  assert.deepEqual(toggleFollow(['espn:nba:BOS'], 'espn:nfl:NE', true), ['espn:nba:BOS', 'espn:nfl:NE']);
  assert.deepEqual(toggleFollow(['espn:nba:BOS', 'espn:nfl:NE'], 'espn:nba:BOS', false), ['espn:nfl:NE']);
  assert.deepEqual(toggleFollow([], 'nope', true), []);
  assert.deepEqual(
    teamGroups([
      { k: 'espn:nba:BOS', n: 'Boston Celtics', lg: 'NBA' },
      { k: 'espn:nba:NYK', n: 'New York Knicks', lg: 'NBA' },
      { k: 'bad', n: 'x', lg: 'NBA' },
      { k: 'espn:nfl:NE', n: 'New England Patriots', lg: 'NFL' },
    ]),
    [
      { lg: 'NBA', teams: [{ k: 'espn:nba:BOS', n: 'Boston Celtics' }, { k: 'espn:nba:NYK', n: 'New York Knicks' }] },
      { lg: 'NFL', teams: [{ k: 'espn:nfl:NE', n: 'New England Patriots' }] },
    ],
  );
});

test('strings: pill + Final in the shell (guide), the rest lazy (sports)', () => {
  assert.equal(en.guide.liveNow, 'Live Now');
  assert.equal(en.guide.final, 'Final');
  for (const k of ['title', 'follow', 'hint', 'started', 'close', 'toastText', 'empty', 'at', 'live', 'noScores', 'closeView', 'off', 'offHint', 'noTeams', 'err', 'other'])
    assert.ok(en.sports[k], k);
  assert.ok(en.sports.following.one && en.sports.following.other);
});

test('LiveNow picker row reads "<matchup> (<Team> Feed)"', () => {
  const s = src('LiveNow.svelte');
  assert.match(s, /const feedText = \(e, f\) => `\$\{matchup\(e\)\} \$\{feedTag\(f, e\.fs\)\}`/);
  assert.match(s, /\{feedText\(pick, f\)\}/);
});

test('LiveNow Back: window capture handler, picker -> games -> close, focus back to the game card', () => {
  const s = src('LiveNow.svelte');
  assert.match(s, /addEventListener\('keydown', winKey, true\)/);
  assert.match(s, /removeEventListener\('keydown', winKey, true\)/);
  assert.match(s, /if \(pick\) unpick\(\);\s*else onclose\?\.\(\);/);
  assert.match(s, /function unpick\(\) \{[\s\S]*?tick\(\)\.then\([\s\S]*?\.focus\(/);
  assert.match(s, /use:focusMe=\{i === 0\}/);
});

test('fight card: Prelims / Main Card feed tags, "Home vs Away" matchup', () => {
  const main = { name: 'Boxing' }, pre = { name: 'Boxing Prelims' };
  assert.equal(feedTag(pre, [main, pre]), '(Prelims)');
  assert.equal(feedTag(main, [main, pre]), '(Main Card)');
  assert.equal(feedTag({ name: 'UFC Early Prelims' }), '(Early Prelims)');
  assert.equal(matchup({ sport: 'boxing', a: 'B Fighter', h: 'A Fighter' }), 'A Fighter vs B Fighter');
  assert.equal(matchup({ sport: 'basketball', a: 'GS', h: 'LAC' }), 'GS @ LAC');
});
