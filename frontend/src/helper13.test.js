// 1.1-dev9 ADB helper (frontend): Update via helper button rules, helper run lines / steps, poll delays, deadline
// text, mergeUpdates helper fields, Settings > ADB helper card (lazy, admin, web only, secret never persisted).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  helperBtn, helperKey, statusKey, stepOf, barOf, pollMs, counts, srvCounts, mergeUpdates, clockOf, fireHint,
  histKey, HSTEPS, active, rowCtl, allCounts,
} from './tvapp.js';
import { okHours, cardPollMs, connKey, tvLine, tokState, debounce, POLL_MS } from './helper.js';
import { ADMIN_SECTIONS } from './access.js';

const en = JSON.parse(readFileSync(new URL('./locales/en.json', import.meta.url), 'utf8'));
const get = (k) => k.split('.').reduce((o, p) => o?.[p], en);
const read = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');

const H = { token: true, connected: true, last_seen: 100, version: '1.0' };
const TV = { reachable: true, last_adb_ok: 90, kind: 'android' };
const run = (state, helper = {}, extra = {}) => ({ state, helper: { job: 1, deadline: 0, hstate: '', offline: false, verified: false, ...helper }, stale: false, ...extra });

test('helper button: hidden without a token or during a run, reasons when off, on when all is set', () => {
  const d = { id: 1, app: '1.0', available: '1.1', helper_tv: TV };
  assert.deepEqual(helperBtn(d, H), { show: true, ok: true, why: '' });
  assert.equal(helperBtn(d, { ...H, token: false }).show, false, 'no helper set up: no button');
  assert.equal(helperBtn(d, null).show, false, 'old server: no button');
  assert.equal(helperBtn({ ...d, status: run('waiting') }, H).show, false, 'active run: row shows Cancel');
  assert.equal(helperBtn({ ...d, requested: true }, H).show, false);
  assert.deepEqual(helperBtn({ ...d, available: null }, H), { show: true, ok: false, why: 'devices.upd.upToDate' });
  assert.equal(helperBtn({ ...d, app: null, available: null }, H).why, 'devices.upd.unknownApp');
  assert.deepEqual(helperBtn(d, { ...H, connected: false }), { show: true, ok: false, why: 'devices.upd.h.whyOffline' });
  assert.deepEqual(helperBtn({ ...d, helper_tv: null }, H), { show: true, ok: false, why: 'devices.upd.h.whyNoTv' });
  assert.deepEqual(helperBtn({ ...d, helper_tv: undefined }, H).why, 'devices.upd.h.whyNoTv');
  // a finished helper run does not block
  assert.equal(helperBtn({ ...d, status: run('failed', {}, { finished: 9 }) }, H).ok, true);
  for (const k of ['devices.upd.h.btn', 'devices.upd.h.btnAria', 'devices.upd.h.whyOffline', 'devices.upd.h.whyNoTv'])
    assert.equal(typeof get(k), 'string', k);
});

test('helper run lines: queued / waiting with deadline, offline, installing, helper-installed, verified, failed', () => {
  const now = 1_800_000_000;
  const dl = now + 3600;
  const at = clockOf(dl, now);
  assert.deepEqual(helperKey(run('requested', { deadline: dl }), now), ['devices.upd.h.queued', { time: at }]);
  assert.deepEqual(helperKey(run('waiting', { deadline: dl }), now), ['devices.upd.h.waiting', { time: at }]);
  assert.deepEqual(helperKey(run('waiting', { offline: true }), now), ['devices.upd.h.offline', {}]);
  assert.deepEqual(helperKey(run('installing'), now), ['devices.upd.h.installing', {}]);
  assert.deepEqual(helperKey(run('helper-installed'), now), ['devices.upd.h.installed', {}]);
  assert.deepEqual(helperKey(run('installed', { verified: true }, { via: 'helper-verified' }), now), ['devices.upd.h.verified', {}]);
  assert.deepEqual(helperKey(run('installed', { verified: true }), now), ['devices.upd.h.verified', {}]);
  assert.deepEqual(helperKey(run('installed', {}, { via: 'version', target: '1.1' }), now), ['devices.upd.installedV', { v: '1.1' }]);
  assert.deepEqual(helperKey(run('failed', {}, { detail: 'TV never came online' }), now), ['devices.upd.failedWhy', { detail: 'TV never came online' }]);
  assert.deepEqual(helperKey(run('cancelled'), now), ['devices.upd.cancelled', {}]);
  // statusKey routes helper runs there and never says "No response" (even if a stale flag slipped in)
  assert.deepEqual(statusKey({ status: run('waiting', { deadline: dl }, { stale: true }) }, now), ['devices.upd.h.waiting', { time: at }]);
  assert.equal(get('devices.upd.h.verified'), 'Installed (confirmed by helper; TV has not checked in)');
  assert.match(get('devices.upd.h.queued'), /\{time\}/);
  assert.match(get('devices.upd.h.waiting'), /\{time\}/);
  for (const k of ['offline', 'installing', 'installed', 'fire', 'histOk']) assert.equal(typeof get(`devices.upd.h.${k}`), 'string', k);
  assert.deepEqual(histKey({ result: 'installed', target: '1.1', via: 'helper-verified' }), ['devices.upd.h.histOk', { v: '1.1' }]);
  assert.deepEqual(histKey({ result: 'installed', target: '1.1', via: 'version' }), ['devices.upd.histOk', { v: '1.1' }]);
});

test('deadline text: time only today, date + time otherwise, empty when unset', () => {
  const now = new Date(2026, 11, 16, 10, 0).getTime() / 1000;
  const today = clockOf(now + 3600, now);
  const later = clockOf(now + 3 * 86400, now);
  assert.ok(today && later);
  assert.ok(later.length > today.length, 'other day carries a date');
  assert.equal(clockOf(0, now), '');
  assert.equal(clockOf(null, now), '');
});

test('helper steps, bar, active: helper-installed is active; small step list', () => {
  assert.deepEqual(HSTEPS, ['queued', 'waittv', 'installing', 'checkin', 'installed']);
  for (const s of HSTEPS) assert.equal(typeof get(`devices.upd.hsteps.${s}`), 'string', s);
  assert.equal(stepOf(run('requested')), 0);
  assert.equal(stepOf(run('waiting')), 1);
  assert.equal(stepOf(run('installing')), 2);
  assert.equal(stepOf(run('helper-installed')), 3);
  assert.equal(stepOf(run('installed')), 4);
  assert.equal(stepOf(run('failed', {}, { last: 'installing' })), 2);
  assert.equal(active(run('helper-installed')), true);
  assert.equal(active(run('installed', {}, { finished: 5 })), false);
  assert.equal(barOf(run('waiting')).mode, 'idle', 'may wait hours: no moving bar');
  assert.equal(barOf(run('installing')).mode, 'ind');
  assert.equal(barOf(run('helper-installed')).mode, 'ind');
  assert.equal(rowCtl({ status: run('helper-installed'), available: '1.1' }, '1.1').kind, 'run', 'Cancel stays during check-in wait');
});

test('pollMs: helper queued / waiting 10 s, installing / check-in 2 s, none = no poll, hidden = none', () => {
  const row = (st) => ({ id: 1, status: st });
  assert.equal(pollMs(allCounts([row(run('requested'))]), false), 10000);
  assert.equal(pollMs(allCounts([row(run('waiting', { offline: true }))]), false), 10000);
  assert.equal(pollMs(allCounts([row(run('installing'))]), false), 2000);
  assert.equal(pollMs(allCounts([row(run('helper-installed'))]), false), 2000);
  assert.equal(pollMs(allCounts([row(run('installed', {}, { finished: 9 }))]), false), 0);
  assert.equal(pollMs(allCounts([]), false), 0);
  assert.equal(pollMs(allCounts([row(run('installing'))]), true), 0);
  assert.equal(pollMs(allCounts([row(run('waiting')), row({ state: 'waiting', stale: true })]), false), 10000, '10 s beats 30 s');
  // the server's active count includes helper runs: capped by the rows' own TV-run count
  const list = [row(run('waiting'))];
  const c = srvCounts({ active: 1, stale: 0 }, list);
  assert.deepEqual(c, { active: 0, stale: 0, hfast: 0, hslow: 1 });
  assert.equal(pollMs(c, false), 10000);
  assert.equal(pollMs(srvCounts({ active: 2, stale: 0 }, [...list, row({ state: 'downloading' })]), false), 2000);
  assert.equal(pollMs(srvCounts({ active: 0, stale: 0 }, [{ id: 2, requested: true }]), false), 0, 'server says idle: stop');
});

test('mergeUpdates carries top-level helper and per row helper_tv; array form stays compatible', () => {
  const list = [{ id: 1, name: 'A', helper_tv: TV }, { id: 2, name: 'B', helper_tv: null }];
  const j = { helper: H, devices: [{ id: 1, helper_tv: null, status: run('waiting') }, { id: 2, helper_tv: TV }] };
  const m = mergeUpdates(list, j);
  assert.deepEqual(m.helper, H);
  assert.equal(m.list[0].helper_tv, null);
  assert.equal(m.list[0].name, 'A');
  assert.deepEqual(m.list[1].helper_tv, TV);
  assert.equal(m.fresh, false);
  assert.equal(mergeUpdates(list, { devices: j.devices }).helper, null, 'old server: no helper');
  assert.ok(!('helper' in mergeUpdates(list, j.devices)), 'array form: keep what you had');
  assert.deepEqual(counts([{ status: run('waiting') }]), { active: 0, stale: 0 }, 'helper runs never in TV counts');
  const src = read('./Devices.svelte');
  assert.match(src, /mergeUpdates\(list, j\)/);
  assert.match(src, /helper = j\.helper \?\? null/);
  assert.match(src, /srv = srvCounts\(j, list\)/);
});

test('Fire hint only on a Fire TV with an open helper run', () => {
  assert.equal(fireHint({ helper_tv: { kind: 'fire' }, status: run('waiting') }), true);
  assert.equal(fireHint({ helper_tv: { kind: 'fire' }, status: run('installed', {}, { finished: 1 }) }), false);
  assert.equal(fireHint({ helper_tv: { kind: 'android' }, status: run('waiting') }), false);
  assert.equal(fireHint({ helper_tv: { kind: 'fire' }, status: { state: 'waiting' } }), false, 'TV run: no hint');
  const up = read('./UpdateProgress.svelte');
  assert.match(up, /fireHint\(d\)/);
  assert.match(up, /class:stale=\{st\?\.stale && run && !hr\}/);
  assert.match(up, /\{#if !hr\}<small>\{t\('devices\.upd\.retryHint'\)\}/);
});

test('Devices wiring: helper-update POST, retry asks the helper again, button gated, never in TV mode', () => {
  const s = read('./Devices.svelte');
  assert.match(s, /`\/api\/devices\/\$\{id\}\/\$\{how\}`/);
  assert.match(s, /update\(d\.id, 'helper-update'\)/);
  assert.match(s, /onretry=\{\(\) => update\(d\.id, d\.status\?\.helper \? 'helper-update' : 'update'\)\}/);
  const at = s.indexOf("t('devices.upd.h.btn')");
  assert.ok(at > 0);
  const gate = s.lastIndexOf('{#if !TVM}', at);
  assert.ok(gate > 0 && s.indexOf('{@const hb = helperBtn(d, helper)}', gate) < at, 'inside the !TVM block');
  assert.ok(s.lastIndexOf('{#if hb.show}', at) > gate);
  // no new timers in Devices: still the one poll timer
  assert.equal((s.match(/setTimeout\(/g) || []).length, 1);
});

test('helper card: deadline hours, poll only while seen, status lines, token state', () => {
  assert.equal(okHours('1'), 1);
  assert.equal(okHours(72), 72);
  assert.equal(okHours(' 24 '), 24);
  for (const v of ['0', '73', '1.5', '-1', '', 'x', null, '100']) assert.equal(okHours(v), null, String(v));
  assert.equal(cardPollMs(true, false), POLL_MS);
  assert.equal(POLL_MS, 10000);
  assert.equal(cardPollMs(false, false), 0);
  assert.equal(cardPollMs(true, true), 0);
  assert.deepEqual(connKey(null, 100), ['helper.st.never', {}]);
  assert.deepEqual(connKey({ last_seen: 70, connected: true }, 100), ['helper.st.on', { seen: ['devices.ago.now', {}] }]);
  assert.equal(connKey({ last_seen: 1, connected: false }, 4000)[0], 'helper.st.off');
  assert.deepEqual(tvLine({ reachable: false, last_adb_ok: null }, 100), { reach: 'helper.tv.noReach', adb: ['helper.tv.adbNever', {}] });
  assert.equal(tvLine({ reachable: true, last_adb_ok: 40 }, 100).reach, 'helper.tv.reach');
  assert.equal(tokState({ exists: false }, ''), 'none');
  assert.equal(tokState({ exists: true }, ''), 'set');
  assert.equal(tokState({ exists: true }, 'abc'), 'new');
});

test('debounce: one trailing call, cancel leaves no timer', async () => {
  const got = [];
  const f = debounce((n) => got.push(n), 5);
  f(1);
  f(2);
  assert.equal(f.pending(), true);
  await new Promise((r) => setTimeout(r, 20));
  assert.deepEqual(got, [2]);
  f(3);
  f.cancel();
  assert.equal(f.pending(), false);
  await new Promise((r) => setTimeout(r, 20));
  assert.deepEqual(got, [2]);
});

test('helper secret is never persisted: local state only, cleared on Done and unmount', () => {
  const s = read('./HelperSettings.svelte');
  const h = read('./helper.js');
  for (const src of [s, h]) {
    assert.ok(!/localStorage|sessionStorage|indexedDB|document\.cookie/.test(src), 'no storage');
    assert.ok(!/from '\.\/(?!i18n\.)[\w-]+\.svelte\.js'/.test(src), 'no shared store import (i18n only)');
  }
  assert.match(s, /let secret = \$state\(''\)/);
  assert.match(s, /secret = ''; \/\/ never outlives the card/);
  assert.match(s, /function done\(\) \{\s*secret = '';/);
  assert.ok(!/console\./.test(s));
  // poll: on mount once, then only while seen; cleaned up
  assert.match(s, /new IntersectionObserver/);
  assert.match(s, /io\?\.disconnect\(\)/);
  assert.match(s, /clearTimeout\(pollT\)/);
  assert.match(s, /save\.cancel\(\)/);
  assert.match(s, /removeEventListener\('visibilitychange', vis\)/);
  assert.ok(!/setInterval\(/.test(s), 'no interval');
  assert.match(s, /helperDeadlineHours: n/);
  assert.match(s, /tools\/adb-helper\/README\.md/);
});

test('helper card is lazy, admin only, web only, never kids, after TV app in the tvs group (1.1-dev11)', () => {
  const s = read('./Settings.svelte');
  assert.match(s, /\{#if shows\(who, 'helper'\) && !TV && !PR\.k\.kids\[PR\.active\]\}\{#await lazy\(import\('\.\/HelperSettings\.svelte'\), 'helper', 'devices'\)/);
  assert.ok(!/^\s*import .*HelperSettings/m.test(s), 'no static import');
  const tvs = s.indexOf('data-grp="tvs"');
  const people = s.indexOf('data-grp="people"');
  const tv = s.indexOf("import('./TvAppSettings.svelte')");
  const hp = s.indexOf("import('./HelperSettings.svelte')");
  assert.ok(tvs > 0 && tvs < tv && tv < hp && hp < people);
  assert.ok(ADMIN_SECTIONS.includes('helper'));
  for (const k of ['title', 'hint', 'st.on', 'st.off', 'st.never', 'tok.create', 'tok.rotate', 'tok.revoke', 'tok.once', 'tok.copy', 'tok.done', 'dl.err', 'setup.s1', 'setup.s5'])
    assert.equal(typeof get(`helper.${k}`), 'string', k);
});

test('no real hosts or addresses in the new strings / sources', () => {
  const blob = [JSON.stringify(en.helper), JSON.stringify(en.devices.upd.h), read('./HelperSettings.svelte'), read('./helper.js')].join('\n');
  assert.ok(!/\b(?:10|172|192\.168)\.\d+\.\d+/.test(blob));
  assert.ok(!/([0-9a-f]{2}:){5}[0-9a-f]{2}/i.test(blob));
  assert.ok(!/https?:\/\//.test(blob));
});
