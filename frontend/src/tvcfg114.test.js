// node --test frontend/src/tvcfg114.test.js
// 1.1.4-dev1 TV barebones phase 1: a TV is never an admin in the UI, admin / editor cards and the Server tab are web
// only, clear Continue watching / history stay on TVs, server-pushed TV config (tvcfg.js) and its engine gate.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { ADMIN_SECTIONS, isAdmin, shows } from './access.js';
import { FIELDS, DEF, cfgOf, diffOf, srvWeb, tvc, startTvCfg, KEY, okFull } from './tvcfg.js';
import { npLive, natOk } from './livegate.js';

const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');
const body = (f) => {
  const s = src(f);
  return s.slice(s.indexOf('</script>'));
};

test('device token / TV mode: never an admin in the UI (the old bug: device status read as "login off")', () => {
  const dev = { enabled: false, user: null, remember: false, device: true, tv: true }; // /api/auth/status for a token
  assert.equal(isAdmin(dev), false);
  assert.equal(isAdmin({ enabled: false, user: null, device: true }), false);
  assert.equal(isAdmin({ enabled: true, user: { admin: true }, tv: true }), false); // admin signed in on a TV browser
  assert.equal(isAdmin({ enabled: false, user: null, device: false, tv: false }), true); // web, LOGIN=off: unchanged
  assert.equal(isAdmin(null), true); // status unknown on the web: unchanged
  for (const s of ADMIN_SECTIONS) assert.equal(shows(dev, s), false, s);
  for (const s of ['player', 'layout', 'language']) assert.equal(shows(dev, s), true, s);
});

test('session.js keeps the device flag and the TV mode flag', () => {
  const s = src('./session.js');
  assert.match(s, /who\.device = !!s\.device;/);
  assert.match(s, /tv: typeof document !== 'undefined' && document\.documentElement\.classList\.contains\('tv'\)/);
});

test('Settings on a TV: no content editors, no People group (profiles editor, Account), clear buttons stay', () => {
  const s = src('./Settings.svelte');
  assert.match(s, /const contentOn = !TV;/);
  assert.match(s, /const peopleOn = \$derived\(!TV \|\| shows\(who, 'profiles'\)\);/);
  assert.match(s, /\(g !== 'content' \|\| contentOn\) && \(g !== 'people' \|\| peopleOn\)/);
  const b = body('./Settings.svelte');
  const cOpen = b.indexOf('{#if contentOn}');
  const cClose = b.indexOf('{/if}\n    <div class="grp" data-grp="look"');
  assert.ok(cOpen > 0 && cClose > cOpen, 'content group gated');
  for (const m of ['TvRowsSettings', 'HiddenSettings', 'ChanCollSettings', 'SmartSettings', 'SportsSettings']) {
    const at = b.indexOf(m);
    assert.ok(at > cOpen && at < cClose, `${m} inside the content gate`);
  }
  assert.match(b, /\{#if peopleOn\}\s*<div class="grp" data-grp="people"/);
  assert.match(b, /\{#if !TV\}<AuthSettings \/>\{\/if\}/);
  // provider order, profiles editor, Dispatcharr sync, Data tools: behind shows(who, ...) = false on a TV
  for (const sec of ['providers', 'profiles', 'dsync', 'data']) assert.ok(b.includes(`{#if shows(who, '${sec}')}`), sec);
  // clear Continue watching / history: no TV gate (user decision 7: kept on TVs)
  for (const a of ["act('clear-continue'", "act('clear-history'"]) {
    const at = b.indexOf(a);
    const before = b.slice(b.lastIndexOf('<section>', at), at);
    assert.ok(!/TV/.test(before), `${a} must not be TV gated`);
  }
  // the TMDB fill poll runs only where the admin Data rows show
  assert.match(s, /if \(!shows\(who, 'data'\)\) return; \/\/ 1\.1\.4-dev1/);
});

test('Dashboard on a TV: no Server tab, so no 3 s stats poll; Catalog blank card has no Server link', () => {
  const s = src('./Dashboard.svelte');
  assert.match(s, /const tab = \$derived\(TV && tabIn === 'server' \? 'catalog' : tabIn\);/);
  assert.match(s, /\.\.\.\(TV \? \[\] : \[\{ id: 'server'/);
  assert.match(s, /\$effect\(\(\) => \{\s*if \(tab !== 'server'\) return;/); // the poll keys off the derived tab
  assert.match(src('./DashCatalog.svelte'), /\{#if blank === 'empty' && !TV\}<p><a href="#\/dashboard\/server">/);
});

test('tvcfg: shape, defaults (native first), clean / diff', () => {
  assert.deepEqual(DEF, { engine: 'native', passthrough: 'auto', afr: 'vod', ok_fullscreen: true });
  assert.deepEqual(Object.keys(FIELDS), ['engine', 'passthrough', 'afr', 'ok_fullscreen']);
  assert.deepEqual(cfgOf(null), DEF);
  assert.deepEqual(cfgOf([]), DEF);
  assert.deepEqual(cfgOf({ engine: 'web', afr: 'nope', ok_fullscreen: 'true', x: 1 }), { ...DEF, engine: 'web' });
  assert.deepEqual(diffOf({ ...DEF, engine: 'web' }, DEF), { engine: 'web' });
  assert.deepEqual(diffOf(DEF, DEF), {});
  assert.equal(srvWeb({ engine: 'web' }), true);
  assert.equal(srvWeb(DEF), false);
  assert.equal(srvWeb(), false); // module copy starts at DEF
});

test('engine gate: server "web" keeps live on the web player; "native" leaves the app in charge', () => {
  const app = { np: () => '{}', npEnabled: () => true, npVer: () => 8 };
  assert.equal(npLive(app), true);
  assert.equal(npLive(app, { ...DEF, engine: 'web' }), false);
  assert.equal(npLive({ ...app, npEnabled: () => false }, DEF), false); // the app's own Web / auto-off still wins
  const o = { tv: true, full: true, i: 0, active: 0, tiles: [{ ch: 1 }], cc: false, web: false, app };
  assert.equal(natOk(o), true);
  // VOD: same gate, reason 'srv' (Toolbox engine line), checked before the app's npEnabled
  const v = src('./VodPlayer.svelte');
  assert.match(v, /m !== 'auto' \? 'mode' : srvWeb\(\) \? 'srv' : window\.ZappApp\.npEnabled\?\.\(\) !== true \? 'off'/);
  assert.match(v, /import \{ srvWeb(, ptAfr)? \} from '\.\/tvcfg\.js';/);
  assert.ok(JSON.parse(src('./locales/en.json')).tools.eng.why.srv);
});

test('startTvCfg: device only, stored copy first, one GET on idle, bad answers ignored', async () => {
  const calls = [];
  startTvCfg(false, (u) => (calls.push(u), Promise.resolve(null)));
  await new Promise((r) => setTimeout(r, 400));
  assert.equal(calls.length, 0); // web browser: nothing
  const store = {};
  globalThis.localStorage = { getItem: (k) => store[k] ?? null, setItem: (k, v) => (store[k] = v) };
  store[KEY] = JSON.stringify({ engine: 'web' });
  let answer = { id: 1, tv_config: { engine: 'native', afr: 'all' } };
  startTvCfg(true, (u) => (calls.push(u), Promise.resolve({ ok: true, json: () => Promise.resolve(answer) })));
  assert.equal(tvc.engine, 'web'); // stored copy at once
  await new Promise((r) => setTimeout(r, 400));
  assert.deepEqual(calls, ['/api/device/me']);
  assert.deepEqual(tvc, { ...DEF, afr: 'all' });
  assert.deepEqual(JSON.parse(store[KEY]), { ...DEF, afr: 'all' });
  answer = { id: 1 }; // old server: no tv_config -> unchanged
  startTvCfg(true, () => Promise.resolve({ ok: true, json: () => Promise.resolve(answer) }));
  await new Promise((r) => setTimeout(r, 400));
  assert.equal(tvc.afr, 'all');
  delete globalThis.localStorage;
  assert.match(src('./main.js'), /setWho\(s\);\n\s*startTvCfg\(who\.device\);/);
});

test('web Settings > TVs: TvConfig lazy chunk with the list data, admin routes only', () => {
  const d = src('./Devices.svelte');
  assert.match(d, /tvCfg = j\.tv_config \?\? null;/);
  assert.match(d, /\{#if tvCfg && !TVM\}\{#await import\('\.\/TvConfig\.svelte'\) then M\}<M\.default devs=\{list\} cfg=\{tvCfg\} \/>/);
  const c = src('./TvConfig.svelte');
  assert.ok(c.includes("put('/api/devices/config'"));
  assert.ok(c.includes('put(`/api/devices/${id}`, { config:'));
  assert.ok(!/setInterval|setTimeout/.test(c), 'no timers');
  const en = JSON.parse(src('./locales/en.json')).devices.cfg;
  for (const k of Object.keys(FIELDS)) {
    assert.ok(en.k[k], k);
    for (const v of FIELDS[k]) assert.ok(en.v[k][String(v)], `${k}.${v}`);
  }
});

test('okFull (Phase 2): on unless the server says false; no config / no cache / server down = on', () => {
  assert.equal(okFull({}), true); // absent
  assert.equal(okFull(null), true);
  assert.equal(okFull(undefined), true); // default arg = tvc
  assert.equal(okFull(DEF), true);
  assert.equal(okFull(cfgOf(null)), true); // empty cache
  assert.equal(okFull(cfgOf({ ok_fullscreen: 'false' })), true); // junk is not false
  assert.equal(okFull({ ok_fullscreen: true }), true);
  assert.equal(okFull({ ok_fullscreen: false }), false);
  assert.equal(okFull(cfgOf({ ok_fullscreen: false })), false);
  const keep = tvc.ok_fullscreen;
  tvc.ok_fullscreen = false;
  assert.equal(okFull(), false); // reads the live tvc
  tvc.ok_fullscreen = keep;
  assert.equal(okFull(), keep !== false);
});
