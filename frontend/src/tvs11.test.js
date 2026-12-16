// node --test frontend/src/tvs11.test.js (1.1-dev11 Settings > TVs and updates + scheduled TV update)
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  TABS, TAB_KEY, tabFrom, tabKey, statusOf, statusKeys, wall, fmtWall, dayName, formOf, schedCheck, flipDay, untilKey,
  lastRunKeys, REASONS, DEF,
} from './tvs.js';

const read = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');
const en = JSON.parse(read('./locales/en.json'));
const get = (k) => k.split('.').reduce((o, x) => (o && typeof o === 'object' ? o[x] : undefined), en);

test('tabs: names, stored value, keyboard (arrows wrap, Home / End, other keys ignored)', () => {
  assert.deepEqual(TABS, ['tvs', 'app', 'helper']);
  assert.equal(tabFrom('helper'), 'helper');
  assert.equal(tabFrom(null), 'tvs');
  assert.equal(tabFrom('bogus'), 'tvs');
  assert.equal(tabKey('ArrowRight', 0, 3), 1);
  assert.equal(tabKey('ArrowRight', 2, 3), 0);
  assert.equal(tabKey('ArrowLeft', 0, 3), 2);
  assert.equal(tabKey('ArrowLeft', 2, 3), 1);
  assert.equal(tabKey('Home', 2, 3), 0);
  assert.equal(tabKey('End', 0, 3), 2);
  assert.equal(tabKey('Enter', 0, 3), -1);
  assert.equal(tabKey('ArrowDown', 0, 3), -1);
  assert.equal(TAB_KEY, 'zapp.tvsTab');
});

test('status line: counts, helper state, next run, schedule kept across events without one', () => {
  const j = {
    devices: [{ app: '1.2', available: null }, { app: '1.1', available: '1.2' }, { app: null, available: null }],
    helper: { token: true, connected: true },
    schedule: { mode: 'daily', next_run: { at: '2026-12-17T03:00+00:00', ts: 1, tz: 'UTC' } },
  };
  const s = statusOf(j);
  assert.deepEqual(s, { n: 3, ok: 1, helper: 'on', next: j.schedule.next_run });
  assert.equal(statusOf({ devices: [], helper: { token: true, connected: false } }).helper, 'off');
  assert.equal(statusOf({ devices: [], helper: { token: false } }).helper, 'none');
  assert.equal(statusOf({ devices: [] }).helper, 'none');
  assert.equal(statusOf({ devices: [], helper: null }, s).next, s.next); // poll event: schedule kept
  assert.equal(statusOf({ devices: [], schedule: { mode: 'off', next_run: null } }, s).next, null);
  assert.equal(statusOf(null).n, 0);
  // text as Settings shows it (plural handled by the caller)
  const txt = (s2) =>
    statusKeys(s2, (nr) => fmtWall(nr, 'en'))
      .map(([k, p]) => {
        const v = get(k);
        const str = typeof v === 'object' ? v[p.count === 1 ? 'one' : 'other'] : v;
        return str.replace(/\{(\w+)\}/g, (_, x) => p[x]);
      })
      .join(', ');
  assert.equal(txt(s), '3 TVs, 1 up to date, helper connected, next scheduled update Thu, Dec 17, 03:00 UTC');
  assert.equal(txt({ n: 1, ok: 1, helper: 'none', next: null }), '1 TV, 1 up to date, helper not set up, no scheduled update');
  assert.equal(txt({ n: 0, ok: 0, helper: 'off', next: null }), '0 TVs, 0 up to date, helper offline, no scheduled update');
  assert.deepEqual(statusKeys(null), []);
});

test('server wall time: ISO with offset -> date / time / tz, weekday names Monday first', () => {
  assert.deepEqual(wall({ at: '2026-12-17T03:00-05:00', tz: 'EST' }), { date: '2026-12-17', y: 2026, m: 12, d: 17, time: '03:00', tz: 'EST' });
  assert.equal(wall({ at: 'junk' }), null);
  assert.equal(wall(null), null);
  assert.equal(fmtWall({ at: '2026-12-21T22:30-06:00', tz: 'America/Chicago' }, 'en'), 'Mon, Dec 21, 22:30 America/Chicago');
  assert.equal(fmtWall(null, 'en'), '');
  assert.equal(dayName(0, 'en'), 'Mon');
  assert.equal(dayName(6, 'en', 'long'), 'Sunday');
});

test('schedule form: defaults, strict checks, weekly days, body shape', () => {
  assert.deepEqual(formOf(null), DEF);
  assert.deepEqual(formOf({ mode: 'weekly', days: [2] }).days, [2]);
  const f = formOf({ mode: 'weekly', time: '22:30', days: [4, 0, 4], via: 'helper', approve: false });
  const c = schedCheck(f);
  assert.ok(c.ok);
  assert.deepEqual(c.body, { mode: 'weekly', time: '22:30', days: [0, 4], via: 'helper', approve: false });
  assert.deepEqual(schedCheck({ ...DEF, mode: 'daily', days: [1] }).body.days, []);
  assert.deepEqual(schedCheck({ ...DEF, time: '24:00' }).errs, { time: 'tvapp.sched.errTime' });
  assert.deepEqual(schedCheck({ ...DEF, time: '3:00' }).errs, { time: 'tvapp.sched.errTime' });
  assert.deepEqual(schedCheck({ ...DEF, mode: 'weekly', days: [] }).errs, { days: 'tvapp.sched.errDays' });
  assert.deepEqual(schedCheck({ ...DEF, mode: 'weekly', days: [7] }).errs, { days: 'tvapp.sched.errDays' });
  assert.ok(schedCheck({ ...DEF, mode: 'hourly' }).errs.mode);
  assert.ok(schedCheck({ ...DEF, via: 'adb' }).errs.via);
  assert.deepEqual(flipDay([0, 4], 4), [0]);
  assert.deepEqual(flipDay([4], 1), [1, 4]);
  for (const k of ['errTime', 'errDays', 'errMode', 'errVia']) assert.equal(typeof get(`tvapp.sched.${k}`), 'string', k);
});

test('next-run text: until key and last-run summary', () => {
  assert.deepEqual(untilKey(1000 + 30, 1000), ['tvapp.sched.in.min', { n: 1 }]);
  assert.deepEqual(untilKey(1000 + 1800, 1000), ['tvapp.sched.in.min', { n: 30 }]);
  assert.deepEqual(untilKey(1000 + 5 * 3600, 1000), ['tvapp.sched.in.h', { n: 5 }]);
  assert.deepEqual(untilKey(1000 + 3 * 86400, 1000), ['tvapp.sched.in.d', { n: 3 }]);
  assert.equal(lastRunKeys(null), null);
  assert.deepEqual(lastRunKeys({ note: 'no stored app', requested: 0 }).sum, ['tvapp.sched.res.noApk', {}]);
  assert.deepEqual(lastRunKeys({ note: 'nothing to do', requested: 0 }).sum, ['tvapp.sched.res.nothing', {}]);
  const l = lastRunKeys({ requested: 3, via: { app: 1, helper: 1, queued: 1 }, trigger: 'manual',
    skipped: { 'update already running': 2, 'helper: the helper does not know this TV': 1 } });
  assert.deepEqual(l.sum, ['tvapp.sched.res.asked', { n: 3, app: 1, helper: 1, queued: 1 }]);
  assert.ok(l.manual);
  assert.deepEqual(l.skipped, [['tvapp.sched.why.running', 'update already running', 2], [null, 'helper: the helper does not know this TV', 1]]);
  for (const k of Object.values(REASONS)) assert.equal(typeof get(k), 'string', k);
  for (const k of ['res.noApk', 'res.nothing', 'res.asked', 'in.min', 'in.h', 'in.d']) assert.equal(typeof get(`tvapp.sched.${k}`), 'string', k);
});

test('TvsSection: tablist a11y, lazy panes, remembers the tab, no timers, status from events', () => {
  const s = read('./TvsSection.svelte');
  assert.match(s, /role="tablist"/);
  assert.match(s, /role="tab" id="tvs-tab-\{k\}" aria-controls="tvs-pane-\{k\}" aria-selected=\{tab === k\}/);
  assert.match(s, /tabindex=\{tab === k \? 0 : -1\}/);
  assert.match(s, /onkeydown=\{\(e\) => onkey\(e, i\)\}/);
  assert.match(s, /role="tabpanel" id="tvs-pane-\{k\}" aria-labelledby="tvs-tab-\{k\}" hidden=\{tab !== k\}/);
  assert.match(s, /\{#if opened\[k\]\}/); // a pane mounts on first open only
  assert.match(s, /sessionStorage\.getItem\(TAB_KEY\)/);
  assert.match(s, /sessionStorage\.setItem\(TAB_KEY, v\)/);
  assert.ok(!/setInterval|setTimeout/.test(s), 'no timers');
  assert.match(s, /addEventListener\('zapp:devices'/);
  assert.match(s, /removeEventListener\('zapp:devices'/);
  assert.match(s, /if \(!opened\.tvs\) summary\(\);/); // own GET only when the TVs pane is not the first one
  assert.ok(!/<h2/.test(s), 'the group heading is the only h2');
  assert.ok(!/lazy\(import\('\.\/TvsSection/.test(read('./Settings.svelte')), 'strings ride in settings (no new i18n section: main index unchanged)');
  for (const k of TABS) assert.equal(typeof get(`settings.tvs.tab.${k}`), 'string', k);
  for (const k of ['aria', 'tabsAria', 'st.ok', 'st.next', 'st.noNext', 'st.helper.on', 'st.helper.off', 'st.helper.none'])
    assert.equal(typeof get(`settings.tvs.${k}`), 'string', k);
  assert.equal(typeof get('settings.tvs.st.tvs.one'), 'string');
});

test('Settings: TVs and updates group = one lazy card with 3 snippet panes; panes have no card or h2 of their own', () => {
  const s = read('./Settings.svelte');
  assert.match(s, /\{#await import\('\.\/TvsSection\.svelte'\) then M\}<M\.default dev=\{tvsDev\} app=\{tvsApp\} helper=\{tvsHelper\} \/>\{\/await\}/);
  assert.ok(!/^\s*import .*(TvsSection|Devices|TvAppSettings|HelperSettings)/m.test(s), 'no static import');
  const grp = s.slice(s.indexOf('data-grp="tvs"'), s.indexOf('data-grp="people"'));
  for (const sn of ['tvsDev', 'tvsApp', 'tvsHelper']) assert.match(grp, new RegExp(`\\{#snippet ${sn}\\(\\)\\}`));
  assert.equal(en.settings.groups.tvs, 'TVs and updates');
  const keys = Object.keys(en.settings.groups);
  assert.ok(keys.indexOf('services') < keys.indexOf('tvs') && keys.indexOf('tvs') < keys.indexOf('people'));
  for (const f of ['./TvAppSettings.svelte', './HelperSettings.svelte']) {
    const c = read(f);
    const markup = c.slice(c.indexOf('</script>'), c.indexOf('<style>'));
    assert.ok(!/<section|<h2/.test(markup), f);
  }
  const d = read('./Devices.svelte');
  const sm = d.slice(d.indexOf('{:else}\n  <div class="emb">'), d.indexOf('<style>'));
  assert.ok(sm.length > 100 && !/<section|<h2/.test(sm), 'Devices settings mode: no card');
  assert.match(sm, /\{#if pairOpen\}\s*\{@render form\(\)\}/); // Pair a TV opens the same form inline
  assert.match(d, /new CustomEvent\('zapp:devices'/);
  assert.ok(!/setInterval\(poll|setInterval\(load/.test(d));
});

test('TvSchedule: form a11y, Save + Run now, no polling, strings exist, no hosts', () => {
  const s = read('./TvSchedule.svelte');
  assert.match(s, /type="time"/);
  assert.match(s, /<fieldset[^>]*class="days"/);
  assert.match(s, /<legend>\{t\('tvapp\.sched\.days'\)\}<\/legend>/);
  assert.match(s, /aria-label=\{dayName\(d, locale\(\), 'long'\)\}/);
  assert.match(s, /fetch\('\/api\/tvapp\/schedule\/run', \{ method: 'POST' \}\)/);
  assert.match(s, /JSON\.stringify\(\{ tvAppSchedule: c\.body \}\)/);
  assert.ok(!/setInterval|setTimeout/.test(s), 'no timers');
  const tv = read('./TvAppSettings.svelte');
  assert.match(tv, /\{#if sched\}<TvSchedule data=\{sched\} reload=\{load\} \/>\{\/if\}/);
  const lit = [...s.matchAll(/t\('(tvapp\.sched\.[\w.]+)'/g)].map((m) => m[1]);
  assert.ok(lit.length > 10);
  for (const k of lit) assert.equal(typeof get(k), 'string', k);
  for (const k of ['modes.off', 'modes.daily', 'modes.weekly', 'vias.auto', 'vias.app', 'vias.helper', 'viaHint.auto', 'viaHint.app', 'viaHint.helper'])
    assert.equal(typeof get(`tvapp.sched.${k}`), 'string', k);
  assert.match(get('tvapp.sched.approveHint'), /Sony/);
  const blob = [JSON.stringify(en.settings.tvs), JSON.stringify(en.tvapp.sched), s, read('./TvsSection.svelte'), read('./tvs.js')].join('\n');
  assert.ok(!/\b(?:10|172|192\.168)\.\d+\.\d+/.test(blob));
  assert.ok(!/([0-9a-f]{2}:){5}[0-9a-f]{2}/i.test(blob));
  assert.ok(!/https?:\/\//.test(blob));
});
