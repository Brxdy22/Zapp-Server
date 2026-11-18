// node --test frontend/src/epgwin.test.js (TZ set per test: Node reads process.env.TZ changes at once)
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { H, dayStart, addDays, dayHours, dayQuery, todayHours, dayPills, nextTarget, DayCache, emptyGuide } from './epgwin.js';

const withTZ = (tz, fn) => {
  const old = process.env.TZ;
  process.env.TZ = tz;
  try {
    fn();
  } finally {
    if (old === undefined) delete process.env.TZ;
    else process.env.TZ = old;
  }
};
const L = { today: 'Today', tomorrow: 'Tomorrow' };

test('dayStart / addDays / dayHours: local midnights, DST days 23 / 25 h', () => {
  withTZ('America/New_York', () => {
    const t = Date.parse('2026-11-18T04:07:00Z'); // 23:07 on the 17th in New York
    assert.equal(new Date(dayStart(t)).toISOString(), '2026-11-17T05:00:00.000Z');
    assert.equal(dayHours(dayStart(t)), 24);
    const fall = dayStart(Date.parse('2026-11-01T12:00:00Z')); // US DST ends 1 Nov 2026
    assert.equal(dayHours(fall), 25);
    assert.equal(new Date(addDays(fall, 1)).toISOString(), '2026-11-02T05:00:00.000Z');
    const spring = dayStart(Date.parse('2026-03-08T12:00:00Z'));
    assert.equal(dayHours(spring), 23);
    assert.equal(dayQuery(fall), 'start=2026-11-01T04%3A00%3A00Z&hours=25');
  });
  withTZ('Europe/Berlin', () => {
    const d = dayStart(Date.parse('2026-10-25T10:00:00Z'));
    assert.equal(dayHours(d), 25);
    assert.equal(new Date(d).toISOString(), '2026-10-24T22:00:00.000Z');
  });
  withTZ('Asia/Kolkata', () => {
    const d = dayStart(Date.parse('2026-11-18T04:00:00Z'));
    assert.equal(new Date(d).toISOString(), '2026-11-17T18:30:00.000Z'); // 15 min aligned start (server ALIGN)
    assert.equal(dayHours(d), 24);
  });
});

test('dayPills: Today, Tomorrow, then weekday + day in the UI locale', () => {
  withTZ('UTC', () => {
    const today = dayStart(Date.parse('2026-11-18T09:00:00Z')); // Wednesday
    const en = dayPills(today, 'en', L);
    assert.equal(en.length, 7);
    assert.deepEqual(en.slice(0, 3).map((p) => p.label), ['Today', 'Tomorrow', 'Fri 20']);
    assert.equal(en[6].label, 'Tue 24');
    assert.equal(en[6].day, Date.parse('2026-11-24T00:00:00Z'));
    const fr = dayPills(today, 'fr', { today: "Aujourd'hui", tomorrow: 'Demain' });
    assert.equal(fr[2].label, 'ven. 20');
    assert.equal(dayPills(today, 'not a locale!', L)[2].label.length > 0, true); // bad tag: browser default
    assert.equal(dayPills(today, 'en', L, 3).length, 3);
  });
  withTZ('America/New_York', () => {
    // pill days across the DST change stay on local midnights (no 23:00 drift)
    const p = dayPills(dayStart(Date.parse('2026-10-30T16:00:00Z')), 'en', L);
    for (const x of p) assert.equal(new Date(x.day).getHours(), 0);
    assert.equal(p[2].label, 'Sun 1');
  });
});

test('todayHours / nextTarget: Today grows to midnight, then the next day, last pill stops', () => {
  withTZ('UTC', () => {
    const now = Date.parse('2026-11-18T06:20:00Z');
    const base = now - H;
    const today = dayStart(now);
    assert.equal(todayHours(base, now), 19); // 05:20 -> 00:20 next day (ceil)
    assert.equal(todayHours(Date.parse('2026-11-18T19:00:00Z'), now), 0); // 12 h already passes midnight
    const end = base + 13 * H;
    assert.deepEqual(nextTarget(end, today, null, base, now), { kind: 'today', hours: 19 });
    assert.deepEqual(nextTarget(base + 19 * H, today, null, base, now), { kind: 'day', day: addDays(today, 1) });
    const eve = Date.parse('2026-11-18T21:00:00Z');
    assert.deepEqual(nextTarget(eve - H + 13 * H, today, null, eve - H, eve), { kind: 'day', day: addDays(today, 1) });
    assert.deepEqual(nextTarget(addDays(today, 3), today, addDays(today, 2), base, now), { kind: 'day', day: addDays(today, 3) });
    assert.equal(nextTarget(addDays(today, 7), today, addDays(today, 6), base, now), null);
  });
});

test('DayCache: LRU cap evicts the oldest, ttl drops stale, get refreshes order', () => {
  const c = new DayCache(2, 1000);
  c.put('a', 1, 0);
  c.put('b', 2, 0);
  assert.equal(c.get('a', 10), 1); // a now newest
  c.put('c', 3, 10);
  assert.equal(c.size, 2);
  assert.equal(c.get('b', 10), null); // evicted
  assert.equal(c.get('a', 10), 1);
  assert.equal(c.get('c', 2000), null); // stale
  assert.equal(c.size, 1);
  c.clear();
  assert.equal(c.size, 0);
  assert.equal(emptyGuide({ channels: {} }), true);
  assert.equal(emptyGuide({ channels: { 1: [] } }), false);
  assert.equal(emptyGuide(null), true);
});

test('Guide: day pills wired (nav row, OK only, abortable fetch, no new sticky layers)', () => {
  const g = readFileSync(new URL('./Guide.svelte', import.meta.url), 'utf8');
  assert.match(g, /class="days" data-nav-row/);
  assert.match(g, /new AbortController\(\)/);
  assert.match(g, /new DayCache\(TV \? 2 : 3\)/);
  assert.match(g, /class:stk=\{!TV \|\| \(p\.x < sx && p\.x \+ p\.w > sx && i >= vr0 && i <= vr1\)\}/); // dev54 rule, tightened
  assert.doesNotMatch(g, /onfocus=\{\(\) => pickDay/); // no fetch on focus
});
