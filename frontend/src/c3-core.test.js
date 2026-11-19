import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  ACCENTS, SWATCH, pushRecent, readRecent, lastOf, RECENT_MAX,
  makeRem, readRems, toggleRem, remOk, splitDue, LEAD, REM_MAX, fromRow, fromRows, toRow,
} from './c3-core.js';

const ch = (id) => ({ id, name: `C${id}`, number: id, logo_id: 7, extra: 'dropped' });

test('recent: newest first, deduped, capped, small records', () => {
  let l = [];
  l = pushRecent(l, ch(1));
  l = pushRecent(l, ch(2));
  l = pushRecent(l, ch(1));
  assert.deepEqual(l.map((c) => c.id), [1, 2]);
  assert.deepEqual(l[0], { id: 1, name: 'C1', number: 1, logo_id: 7 });
  const same = pushRecent(l, ch(1));
  assert.equal(same, l); // no change -> no write
  for (let i = 10; i < 40; i++) l = pushRecent(l, ch(i));
  assert.equal(l.length, RECENT_MAX);
  assert.equal(pushRecent(l, null), l);
});

test('recent: read drops junk', () => {
  assert.deepEqual(readRecent(null), []);
  assert.deepEqual(readRecent('x'), []);
  assert.deepEqual(readRecent([null, { id: 1 }, { id: 2, name: 'B' }, { id: {}, name: 'x' }]), [{ id: 2, name: 'B' }]);
});

test('last channel = newest recent that is not playing', () => {
  const l = [ch(3), ch(2), ch(1)].map((c) => ({ id: c.id, name: c.name }));
  assert.equal(lastOf(l, 3).id, 2);
  assert.equal(lastOf(l, 9).id, 3);
  assert.equal(lastOf(l, undefined).id, 3);
  assert.equal(lastOf([], 3), null);
  assert.equal(lastOf([l[0]], 3), null);
});

const H = 3600e3;
const now = 1_800_000_000_000;
const prog = (s, title = 'Show') => ({ title, s, e: s + H });

test('reminders: toggle on/off, sorted, record shape', () => {
  let l = toggleRem([], ch(5), prog(now + 2 * H, 'Late'));
  l = toggleRem(l, ch(6), prog(now + H, 'Early'));
  assert.deepEqual(l.map((r) => r.title), ['Early', 'Late']);
  assert.deepEqual(makeRem(ch(6), prog(now + H, 'Early')), l[0]);
  assert.deepEqual(Object.keys(l[0]).sort(), ['ch', 'e', 'k', 'logo_id', 'name', 's', 'title']);
  l = toggleRem(l, ch(5), prog(now + 2 * H));
  assert.deepEqual(l.map((r) => r.title), ['Early']);
});

test('reminders: capped', () => {
  let l = [];
  for (let i = 0; i < REM_MAX + 5; i++) l = toggleRem(l, ch(i), prog(now + (i + 1) * 60e3));
  assert.equal(l.length, REM_MAX);
});

test('reminders: only future real programmes', () => {
  assert.equal(remOk(prog(now + 1), now), true);
  assert.equal(remOk(prog(now), now), false);
  assert.equal(remOk(prog(now - H), now), false);
  assert.equal(remOk({ ...prog(now + H), none: true }, now), false);
  assert.equal(remOk(undefined, now), false);
  assert.equal(remOk({ title: 'x' }, now), false);
});

test('reminders: read drops over and junk', () => {
  const ok = makeRem(ch(1), prog(now + H));
  const over = makeRem(ch(2), prog(now - 2 * H));
  assert.deepEqual(readRems([over, ok, null, { k: 1 }, { k: 'x', s: 'a', e: 1 }], now), [ok]);
  assert.deepEqual(readRems({}, now), []);
});

test('reminders: due split + next timer', () => {
  const a = makeRem(ch(1), prog(now + LEAD - 1)); // inside the lead: due
  const b = makeRem(ch(2), prog(now - 60e3)); // started a minute ago, still on: due ("starting now")
  const c = makeRem(ch(3), prog(now + 3 * H)); // later
  const d = makeRem(ch(4), prog(now + H)); // sooner
  const gone = makeRem(ch(5), prog(now - 2 * H)); // over: dropped quietly
  const r = splitDue([a, b, c, d, gone], now);
  assert.deepEqual(r.due.map((x) => x.ch), [1, 2]);
  assert.deepEqual(r.keep.map((x) => x.ch), [3, 4]);
  assert.equal(r.next, d.s - LEAD);
  assert.deepEqual(splitDue([], now), { due: [], keep: [], next: null });
});

test('accent presets match backend + css', () => {
  assert.equal(ACCENTS[0], '');
  for (const a of ACCENTS) assert.match(SWATCH[a], /^#[0-9a-f]{6}$/);
  const py = readFileSync(new URL('../../backend/zapp/settings.py', import.meta.url), 'utf8');
  const m = py.match(/^ACCENTS = \(([^)]*)\)/m);
  assert.deepEqual(m[1].split(',').map((s) => s.trim().replace(/"/g, '')).filter((s, i) => s || i === 0), ACCENTS);
  const css = readFileSync(new URL('./accent.css', import.meta.url), 'utf8');
  for (const a of ACCENTS.slice(1)) assert.equal(css.split(`[data-accent='${a}']`).length - 1, 2, a); // dark + light
});

test('every new UI key exists in en.json', () => {
  const en = JSON.parse(readFileSync(new URL('./locales/en.json', import.meta.url), 'utf8'));
  const get = (k) => k.split('.').reduce((o, p) => o?.[p], en);
  const src = ['C3Settings.svelte', 'RecentRow.svelte', 'RemindBtn.svelte', 'RemindToast.svelte', 'remind-run.js', 'Player.svelte', 'VodPlayer.svelte', 'Keys.svelte']
    .map((f) => readFileSync(new URL('./' + f, import.meta.url), 'utf8'))
    .join('\n');
  const keys = new Set([...src.matchAll(/['"`@]((?:pip|recent|accent|pwa|reminders)\.[a-zA-Z.]+)/g)].map((m) => m[1]));
  for (const a of ACCENTS) keys.add(`accent.${a || 'default'}`);
  assert.ok(keys.size > 20);
  for (const k of keys) assert.ok(get(k) !== undefined, k);
});

test('reminder server rows <-> records (dev65 /api/reminders)', () => {
  const T = 4_000_000_000;
  const rec = fromRow([7, T, T + 1800, 'Show', 'Chan'], new Map([[`7:${T * 1000}`, 42]]));
  assert.deepEqual(rec, { k: `7:${T * 1000}`, ch: 7, name: 'Chan', logo_id: 42, title: 'Show', s: T * 1000, e: (T + 1800) * 1000 });
  assert.deepEqual(toRow(rec), [7, T, T + 1800, 'Show', 'Chan']);
  const local = [{ ...rec }];
  const got = fromRows([[8, T + 60, T + 120, '', 'B'], [7, T, T + 1800, 'Show', 'Chan'], [9, 1, 2, 'past', ''], ['bad']], local, Date.now());
  assert.deepEqual(got.map((x) => [x.ch, x.logo_id]), [[7, 42], [8, null]]); // by start, past + bad out, logo kept
  assert.deepEqual(fromRows(null, [], 0), []);
});
