// dev139 "Report a problem" (web): menu item in the guide row / live tile / TV channel list menus, lazy picker
// chunk, fire-and-forget POST, admin queue in Settings with the badge from the existing /api/sync poll.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  KINDS,
  NOTE_MAX,
  noteOk,
  engOf,
  reportBody,
  applyBody,
  fixOf,
  removeOk,
  guardKey,
  canApply,
  errKey,
  listUrl,
  searchUrl,
  debounce,
  agoOf,
  api,
} from './report-core.js';
import { ADMIN_SECTIONS, shows } from './access.js';

const src = (f) => readFileSync(new URL(`./${f}`, import.meta.url), 'utf8');
const en = JSON.parse(src('locales/en.json'));

// static import graph from main.js (dynamic import() is not followed: that is a lazy chunk)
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

test('menu item "Report a problem" in the guide row, the live tile and the TV channel list menus', () => {
  assert.equal(en.guide.report, 'Report a problem');
  assert.match(src('reportopen.svelte.js'), /label: t\('guide\.report'\), run: \(\) => openReport\(ch, back\)/);
  const g = src('Guide.svelte');
  const ra = g.slice(g.indexOf('function rowActs('), g.indexOf('function collActs('));
  assert.match(ra, /items\.push\(reportItem\(ch, TV \? gridEl : anchor\)\)/);
  assert.ok(ra.indexOf('reportItem(') < ra.indexOf('openActs('));
  const p = src('Player.svelte');
  const ta = p.slice(p.indexOf('function tileActs('), p.indexOf('function recActs('));
  assert.match(ta, /reportItem\(ch, e\.currentTarget\)/);
  const c = src('ChanList.svelte');
  assert.match(c, /data-hold="ok" ontvok=\{okTune\} ontvhold=\{hold\}/);
  assert.match(c, /openActs\(lb\?\.querySelector\('\.row\.on'\) \|\| lb, \[reportItem\(c, lb\)\], lb\)/);
  // short OK still tunes; focus in the menu / picker keeps the list up, Back goes to them
  assert.match(c, /function okTune\(\) \{\s+idle\.poke\(\);\s+tune\(list\[fi\]\);/);
  assert.match(c, /r\.closest\?\.\('\[role="menu"\], \.rpk'\)/);
  assert.match(c, /if \(CL\.close === close\) CL\.close = null;/);
  assert.match(c, /onfocusin=\{backIn\}/);
});

test('picker is a lazy chunk: report.js / ReportPick / Reports / ReportFix / report-core never in the main graph', () => {
  const g = mainGraph();
  assert.ok(g.has('App.svelte') && g.has('Guide.svelte') && g.has('Player.svelte') && g.has('reportopen.svelte.js'));
  for (const f of ['report.js', 'ReportPick.svelte', 'Reports.svelte', 'ReportFix.svelte', 'report-core.js']) assert.ok(!g.has(f), f);
  const a = src('App.svelte');
  assert.match(a, /\{#if RP\.ch\}[\s\S]*?lazy\(import\('\.\/ReportPick\.svelte'\), 'report'\)/);
  assert.match(src('ReportPick.svelte'), /import \{ send \} from '\.\/report\.js';/);
  assert.match(src('Settings.svelte'), /\{#if shows\(who, 'reports'\) && !TV\}\{#await lazy\(import\('\.\/Reports\.svelte'\), 'report'\)/);
  assert.match(src('Reports.svelte'), /\{#await import\('\.\/ReportFix\.svelte'\) then M\}/);
  // the main-bundle part is only the item + open state: no fetch, no timers
  const ro = src('reportopen.svelte.js');
  assert.doesNotMatch(ro, /fetch|setTimeout|setInterval|import\(/);
});

test('badge: open count from the existing /api/sync poll (st.rep), no request of its own', () => {
  const d = src('data.svelte.js');
  assert.match(d, /rep = \$state\(0\);/);
  assert.match(d, /S\.rep = st\.rep > 0 \? Math\.floor\(st\.rep\) : 0;/);
  assert.equal((d.match(/\/api\/reports/g) || []).length, 0);
  // same rule as the line above
  const rep = (st) => (st.rep > 0 ? Math.floor(st.rep) : 0);
  assert.equal(rep({}), 0);
  assert.equal(rep({ rep: 3 }), 3);
  assert.equal(rep({ rep: 0 }), 0);
  const a = src('App.svelte');
  assert.match(a, /n\.id === 'settings' && SY\.rep > 0/);
  assert.match(src('Settings.svelte'), /g === 'system' && SY\.rep > 0 && !TV/);
  assert.match(src('Reports.svelte'), /\{#if SY\.rep > 0\}<b class="cnt">\{SY\.rep\}<\/b>\{\/if\}/);
  // the queue reloads only when that count changes
  assert.match(src('Reports.svelte'), /void SY\.rep;\s+void st;\s+untrack\(load\);/);
});

test('admin only: reports section is admin-gated (shows), web only', () => {
  assert.ok(ADMIN_SECTIONS.includes('reports'));
  assert.equal(shows({ enabled: true, user: { admin: false } }, 'reports'), false);
  assert.equal(shows({ enabled: true, user: { admin: true } }, 'reports'), true);
});

test('no note on TV or for a kid profile; web adult gets one, trimmed and capped', () => {
  assert.equal(noteOk({ tv: true }), false);
  assert.equal(noteOk({ kid: true }), false);
  assert.equal(noteOk({ tv: true, kid: true }), false);
  assert.equal(noteOk({}), true);
  assert.deepEqual(reportBody(5, 'dead', { note: ' x ', tv: true }), { cid: 5, kind: 'dead' });
  assert.deepEqual(reportBody(5, 'dead', { note: 'x', kid: true }), { cid: 5, kind: 'dead' });
  assert.deepEqual(reportBody('7', 'name', { note: '  wrong  ' }), { cid: 7, kind: 'name', note: 'wrong' });
  assert.equal(reportBody(7, 'name', { note: 'a'.repeat(500) }).note.length, NOTE_MAX);
  assert.deepEqual(reportBody(7, 'guide', { note: '   ' }), { cid: 7, kind: 'guide' });
  const p = src('ReportPick.svelte');
  assert.match(p, /const withNote = noteOk\(\{ tv: TV, kid \}\);/);
  assert.match(p, /\{#if withNote\}\s*<input/);
});

test('POST /api/reports payload: kinds, engine, fire-and-forget', async () => {
  assert.deepEqual(KINDS, ['guide', 'timeout', 'dead', 'logo', 'name']);
  for (const k of KINDS) assert.ok(en.report.kind[k], k);
  assert.equal(engOf(3, { playing: 3, off: false, np: {} }), 'native');
  assert.equal(engOf(3, { playing: 3, off: false, hls: {} }), 'hls');
  assert.equal(engOf(3, { playing: 3, off: false }), 'web');
  assert.equal(engOf(3, { playing: 4, off: false, hls: {} }), null);
  assert.equal(engOf(3, { playing: 3, off: true }), null);
  assert.deepEqual(reportBody(3, 'timeout', { eng: 'hls' }), { cid: 3, kind: 'timeout', eng: 'hls' });
  const r = src('report.js');
  assert.match(r, /thanks\(\);\s+return f\('\/api\/reports', \{ method: 'POST'/);
  assert.match(r, /keepalive: true/);
  assert.equal(en.guide.reportSent, 'Thanks, sent'); // shell: the toast host (App) shows it
  const p = src('ReportPick.svelte');
  assert.match(p, /function pick\(kind\) \{\s+send\(ch, kind, \{ note, tv: TV, kid \}\);\s+close\(\);/); // never awaited
});

test('picker keys: Back / Esc close and give focus back, held OK never picks, D-pad stays inside', () => {
  const p = src('ReportPick.svelte');
  assert.match(p, /role="dialog" aria-modal="true"/);
  assert.match(p, /e\.stopPropagation\(\);/);
  assert.match(p, /e\.key === 'Escape' \|\| e\.key === 'GoBack' \|\| e\.key === 'BrowserBack'/);
  assert.match(p, /if \(e\.key === 'Enter' && e\.repeat\) return e\.preventDefault\(\);/);
  assert.match(p, /if \(refocus && back\?\.isConnected\) back\.focus\(\{ preventScroll: true \}\);/);
  assert.match(p, /class="rpk" use:fsHost/);
});

test('apply bodies match the contract', () => {
  assert.deepEqual(applyBody('name', ' New '), { action: 'name', value: 'New' });
  assert.equal(applyBody('name', ''), null);
  assert.equal(applyBody('name', 'x'.repeat(201)), null);
  assert.deepEqual(applyBody('logo', { logo_id: 9 }), { action: 'logo', value: { logo_id: 9 } });
  assert.deepEqual(applyBody('logo', { url: ' https://x.test/a.png ' }), { action: 'logo', value: { url: 'https://x.test/a.png' } });
  assert.equal(applyBody('logo', { url: 'ftp://x' }), null);
  assert.equal(applyBody('logo', { url: 'javascript:alert(1)' }), null);
  assert.deepEqual(applyBody('epg', 12), { action: 'epg', value: { epg_data_id: 12 } });
  assert.deepEqual(applyBody('stream_bottom', 4), { action: 'stream_bottom', value: { stream_id: 4 } });
  assert.deepEqual(applyBody('stream_remove', 4), { action: 'stream_remove', value: { stream_id: 4 } });
  assert.equal(applyBody('stream_remove', '4'), null);
  assert.equal(applyBody('nope', 1), null);
  assert.equal(fixOf('timeout'), 'streams');
  assert.equal(fixOf('dead'), 'streams');
  assert.equal(fixOf('guide'), 'epg');
  assert.equal(fixOf('logo'), 'logo');
  assert.equal(fixOf('name'), 'name');
});

test('busy streams: move to bottom only; guards and status gate Apply', () => {
  assert.equal(removeOk({ fail: { code: 458, busy: true } }), false);
  assert.equal(removeOk({ fail: { code: 404, busy: false } }), true);
  assert.equal(removeOk({ fail: null }), true);
  assert.equal(guardKey('num'), 'report.guardNum');
  assert.equal(guardKey('teamarr'), 'report.guardTeamarr');
  assert.equal(guardKey(null), null);
  assert.equal(en.report.inTeamarr, 'Fix this in Teamarr');
  assert.equal(en.report.guardNum, 'Channel 5000+ is not edited.');
  assert.equal(canApply({ status: 'open', guard: null }), true);
  assert.equal(canApply({ status: 'undone', guard: null }), true);
  assert.equal(canApply({ status: 'applied', guard: null }), false);
  assert.equal(canApply({ status: 'open', guard: 'num' }), false);
  assert.equal(canApply({ status: 'open', guard: 'teamarr' }), false);
  const f = src('ReportFix.svelte');
  assert.match(f, /\{#if removeOk\(s\)\}<button/);
  assert.match(f, /it\.facts\?\.noguide/);
  assert.match(src('Reports.svelte'), /t\('report\.lineupWarn'\)/);
});

test('errors map; undo asks again on "changed" then forces', async () => {
  assert.equal(errKey(403), 'report.err.admin');
  assert.equal(errKey(429, 'rate'), 'report.err.rate');
  assert.equal(errKey(409, 'guard_num'), 'report.err.guardNum');
  assert.equal(errKey(409, 'busy_stream'), 'report.err.busyStream');
  assert.equal(errKey(502, 'upstream'), 'report.err.upstream');
  assert.equal(errKey(500, 'x'), 'report.err.any');
  const r = src('Reports.svelte');
  assert.match(r, /path === 'undo' && r\.d\?\.code === 'changed' && !body\?\.force/);
  assert.match(r, /write\(it, 'undo', force \? \{ force: true \} : \{\}\)/);
  // api(): body JSON, never rejects
  const calls = [];
  const ok = await api('POST', '/api/reports/1/undo', { force: true }, async (u, o) => (calls.push([u, o]), { ok: false, status: 409, json: async () => ({ code: 'changed' }) }));
  assert.deepEqual(ok, { ok: false, status: 409, d: { code: 'changed' } });
  assert.equal(calls[0][1].body, '{"force":true}');
  assert.deepEqual(await api('GET', '/x', undefined, async () => { throw new Error('off'); }), { ok: false, status: 0, d: null });
});

test('search: blank = no request, encoded query, debounced (last call wins)', () => {
  assert.equal(searchUrl('logos', '  '), null);
  assert.equal(searchUrl('epg', 'a b&c'), '/api/reports/epg?q=a%20b%26c');
  assert.equal(listUrl('all'), '/api/reports?st=all');
  assert.equal(listUrl('x'), '/api/reports?st=open');
  const timers = [];
  const got = [];
  const d = debounce((q) => got.push(q), 300, (fn, ms) => (timers.push({ fn, ms, on: true }), timers.length), (id) => id && (timers[id - 1].on = false));
  d('a');
  d('ab');
  d('abc');
  timers.filter((x) => x.on).forEach((x) => x.fn());
  assert.deepEqual(got, ['abc']);
  assert.equal(timers[2].ms, 300);
  assert.match(src('ReportFix.svelte'), /oninput=\{\(\) => later\(q\)\}/);
});

test('when: relative time units', () => {
  const now = 1_000_000_000_000;
  assert.deepEqual(agoOf(now / 1000 - 30, now), [-30, 'second']);
  assert.deepEqual(agoOf(now / 1000 - 600, now), [-10, 'minute']);
  assert.deepEqual(agoOf(now / 1000 - 7200, now), [-2, 'hour']);
  assert.deepEqual(agoOf(now / 1000 - 3 * 86400, now), [-3, 'day']);
});
