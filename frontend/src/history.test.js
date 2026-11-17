// node --test frontend/src/history.test.js
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { PAGE, dayKey, groupDays, rowHref, shareOf, rowKey, dropRow, focusAfter } from './history.js';
import { bannerKey } from './bannerkey.js';
import { holdKind, entryOf } from './tvnav-core.js';

const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');
const at = (y, m, d, h = 12) => new Date(y, m - 1, d, h).getTime() / 1000;

test('history: rows grouped per local day, today / yesterday marked', () => {
  const now = at(2026, 11, 17, 20);
  const rows = [
    { kind: 'movie', id: 1, at: at(2026, 11, 17, 19) },
    { kind: 'episode', id: 2, sid: 9, at: at(2026, 11, 17, 1) },
    { kind: 'movie', id: 3, at: at(2026, 11, 16, 23) },
    { kind: 'movie', id: 4, at: at(2026, 11, 10) },
  ];
  const g = groupDays(rows, now);
  assert.deepEqual(g.map((x) => [x.key, x.rel, x.rows.length]), [
    ['2026-11-17', 0, 2],
    ['2026-11-16', 1, 1],
    ['2026-11-10', null, 1],
  ]);
  assert.equal(dayKey(at(2026, 1, 5)), '2026-01-05');
  assert.deepEqual(groupDays(null, now), []);
  assert.equal(PAGE, 50);
});

test('history: links, share, keys', () => {
  assert.equal(rowHref({ kind: 'movie', id: 7 }), '#/vod/movie/7');
  assert.equal(rowHref({ kind: 'episode', id: 5, sid: 9 }), '#/vod/series/9');
  assert.equal(rowHref({ kind: 'episode', id: 5 }), '#/vod/episode/5/play');
  assert.deepEqual(shareOf(1), { done: true, pct: 100 });
  assert.deepEqual(shareOf(0.426), { done: false, pct: 43 });
  assert.deepEqual(shareOf(undefined), { done: false, pct: 0 });
  assert.deepEqual(shareOf(7), { done: true, pct: 100 });
  assert.equal(rowKey({ kind: 'episode', id: 5 }), 'episode:5');
});

test('history: optimistic remove + focus after', () => {
  const d = { rows: [{ kind: 'movie', id: 1 }, { kind: 'episode', id: 1 }], total: 60, page: 0, pages: 2 };
  const e = dropRow(d, 'movie', 1);
  assert.deepEqual(e.rows, [{ kind: 'episode', id: 1 }]);
  assert.equal(e.total, 59);
  assert.equal(d.rows.length, 2); // not changed in place
  assert.equal(dropRow(d, 'movie', 99), d);
  assert.equal(dropRow(null, 'movie', 1), null);
  assert.equal(focusAfter(5, 2), 2); // the next row takes its place
  assert.equal(focusAfter(5, 4), 3); // last went: the one before
  assert.equal(focusAfter(1, 0), -1); // none left
});

test('history: TV rows are hold targets in the page list, day headers skipped', () => {
  const s = src('./History.svelte');
  assert.match(s, /data-nav-list/);
  assert.match(s, /<a class="main"[^>]*data-hold[^>]*ontvhold=/);
  assert.match(s, /<h2 data-nav-skip>/);
  assert.match(s, /openHistory/);
  assert.match(s, /function menu\(e, r\) \{\s*e\.preventDefault\(\);\s*e\.stopPropagation\(\)/); // App's title menu stays shut
  assert.doesNotMatch(s, /[^o] confirm\(|window\.confirm/); // TV WebView: no dialogs (code, not the comment)
  assert.doesNotMatch(s, /setInterval/); // nothing polls
  // a hold-able row link
  const a = { tagName: 'A', getAttribute: (k) => (k === 'data-hold' ? '' : null) };
  assert.equal(holdKind(a), 'click');
  assert.equal(typeof entryOf, 'function');
});

test('history: own lazy chunk, reached from My Zapp', () => {
  const m = src('./MyZapp.svelte');
  assert.match(m, /import\('\.\/History\.svelte'\)/);
  assert.doesNotMatch(m, /import History/);
  assert.match(m, /href="#\/myzapp\/history"/);
  const ta = src('./titleacts.js');
  assert.match(ta, /export function openHistory/);
  const en = JSON.parse(src('./locales/en.json'));
  for (const k of ['title', 'remove', 'removeLong', 'clear', 'clearAsk', 'pct', 'page', 'empty']) assert.ok(en.hist[k], k);
  assert.ok(en.mine.history);
});

test('reminder banner keys (TV)', () => {
  assert.deepEqual(bannerKey('ArrowRight', 0, 2), { go: 1 });
  assert.deepEqual(bannerKey('ArrowRight', 1, 2), { go: 1 }); // end stays
  assert.deepEqual(bannerKey('ArrowLeft', 0, 2), { go: 0 });
  assert.deepEqual(bannerKey('ArrowDown', -1, 2), { go: 0 });
  assert.deepEqual(bannerKey('ArrowUp', 3, 4), { go: 2 });
  assert.deepEqual(bannerKey('Enter', 0, 2), { ok: true });
  assert.deepEqual(bannerKey('Escape', 0, 2), { close: true });
  assert.equal(bannerKey('MediaPlayPause', 0, 2), null);
  assert.equal(bannerKey('Enter', -1, 0), null);
});

test('reminder banner: Switch now + Dismiss, TV keys in the capture phase, trap only while shown', () => {
  const s = src('./RemindToast.svelte');
  assert.match(s, /reminders\.switch/);
  assert.match(s, /reminders\.dismiss/);
  assert.match(s, /addEventListener\('keydown', key, true\)/);
  assert.match(s, /removeEventListener\('keydown', key, true\)/);
  assert.match(s, /stopImmediatePropagation/);
  assert.match(s, /data-nav-trap=\{TV && list\.length/);
  assert.doesNotMatch(s, /setInterval/);
  const en = JSON.parse(src('./locales/en.json'));
  assert.ok(en.reminders.switch && en.reminders.onNow);
});
