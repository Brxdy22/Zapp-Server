import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { subCss, applySub, SUB_SIZES } from './substyle.js';
import { NativeVideo, subNative, subOf } from './nativeplay.js';

// dev126 (F9 S4): subtitle size / background setting, server subtitles for an embedded track on native direct
const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');
const EN = JSON.parse(src('./locales/en.json'));

test('subCss: defaults add nothing; size scales cues + the native page layer; bg off = outlined text', () => {
  assert.equal(subCss('m', true), '');
  assert.equal(subCss(undefined, undefined), '');
  assert.equal(subCss('junk', true), '');
  assert.match(subCss('l', true), /video::cue\{font-size:125%\}html \.npsub\{font-size:6\.25vh\}/);
  assert.match(subCss('s', true), /font-size:80%/);
  assert.match(subCss('xl', true), /font-size:150%.*7\.5vh/);
  const c = subCss('m', false);
  assert.match(c, /video::cue\{background:transparent;text-shadow:/);
  assert.match(c, /html \.npsub span\{background:transparent/);
  assert.doesNotMatch(c, /font-size/);
  assert.deepEqual(Object.keys(SUB_SIZES), ['s', 'm', 'l', 'xl']);
});

test('applySub: one style element, rewritten only on change, removed for the defaults', () => {
  const els = {};
  let added = 0;
  let writes = 0;
  const doc = {
    head: { appendChild: (e) => ((els[e.id] = e), added++) },
    getElementById: (id) => els[id] || null,
    createElement: () => {
      const e = { id: '', remove: () => delete els[e.id] };
      let tc = '';
      Object.defineProperty(e, 'textContent', { get: () => tc, set: (v) => ((tc = v), writes++) });
      return e;
    },
  };
  applySub('m', true, doc);
  assert.equal(added, 0); // defaults: no DOM work at all
  applySub('l', true, doc);
  assert.equal(added, 1);
  assert.match(els.zsub.textContent, /125%/);
  applySub('l', true, doc);
  assert.equal(writes, 1); // same CSS: not rewritten
  applySub('l', false, doc);
  assert.equal(writes, 2);
  assert.equal(added, 1);
  applySub('m', true, doc);
  assert.equal(els.zsub, undefined);
  applySub('l', true, null); // no document (SSR / tests): no throw
});

test('settings: subSize / subBg defaults + validators match the server', () => {
  const fe = src('./settings.svelte.js');
  assert.match(fe, /subSize: 'm', subBg: true/);
  assert.match(fe, /subSize: \(v\) => \['s', 'm', 'l', 'xl'\]\.includes\(v\)/);
  const be = src('../../backend/zapp/settings.py');
  assert.match(be, /"subSize": "m"/);
  assert.match(be, /"subBg": True/);
  assert.match(be, /"subSize": lambda v: v in \("s", "m", "l", "xl"\)/);
  assert.match(src('./App.svelte'), /if \(z !== 'm' \|\| !b \|\| document\.getElementById\('zsub'\)\) import\('\.\/substyle\.js'\)\.then\(\(m\) => m\.applySub\(z, b\)\)/);
  for (const k of ['subSize', 'subSizeHint', 'size_s', 'size_m', 'size_l', 'size_xl', 'subBg', 'subBgHint']) assert.ok(EN.tracks.settings[k], k);
  for (const k of ['srvSubs', 'srvSubsHint', 'srvSubsPic']) assert.ok(EN.tools[k], k);
});

test('open.sub only for npVer 8 (caller passes undefined to older apps: open unchanged)', () => {
  assert.equal(subNative(8), true);
  assert.equal(subNative(7), false);
  assert.deepEqual(subOf({ size: 'xl', bg: false }), { size: 'xl', bg: false });
  assert.deepEqual(subOf({ size: 'huge', bg: 0 }), { size: 'm', bg: true });
  assert.deepEqual(subOf(null), { size: 'm', bg: true });
  const sent = [];
  const app = { np: (j) => (sent.push(JSON.parse(j)), '{"ok":true}'), npVer: () => 8 };
  const v = new NativeVideo(app, { now: () => 1000, wall: () => 1, doc: null, win: {} });
  v.open({ path: '/api/vod/movies/1/play?mode=auto', fmt: 'file' });
  assert.equal('sub' in sent[0], false);
  v.open({ path: '/api/vod/movies/1/play?mode=auto', fmt: 'file', sub: { size: 'l', bg: true } });
  assert.deepEqual(sent[1].sub, { size: 'l', bg: true });
});

test('VodPlayer: server subtitles = remux on native for this title; toolbox offers it for text subtitles only', () => {
  const vp = src('./VodPlayer.svelte');
  assert.match(vp, /const ss = srvSub && plan === 'direct';/);
  assert.match(vp, /tr\.native\(f, ver, plan === 'direct' && !ss\)/);
  assert.match(vp, /const use = ss \? 'remux' : tr\.mode\(plan\)/);
  assert.match(vp, /play\?mode=\$\{ss \? 'remux' : 'auto'\}/);
  assert.match(vp, /return !s \|\| s\.online \? '' : s\.text \? 'text' : 'pic';/);
  assert.match(vp, /sub = npm\.subNative\(ver\) \? \{ size: S\.subSize, bg: S\.subBg \} : undefined/);
  const tb = src('./Toolbox.svelte');
  assert.match(tb, /\{:else if srvSub\}/);
  assert.match(tb, /vod\.srvSubUse\(\)/);
});
