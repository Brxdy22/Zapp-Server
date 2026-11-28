// dev110 (F2 small batch): A/V offset, channel reorder, Last watched sort, web number entry + text size, audio only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');

// ---------- 1 A/V offset ----------
test('avoffset: clamp to 0..500 in 50 ms steps, step, pick, keys', async () => {
  const { clampAv, stepAv, pickAv, avKey, AV_MAX, AV_STEP } = await import('./avoffset.js');
  assert.equal(AV_MAX, 500);
  assert.equal(AV_STEP, 50);
  assert.equal(clampAv(120), 100);
  assert.equal(clampAv(130), 150);
  assert.equal(clampAv(-200), 0); // audio earlier: not possible with a delay
  assert.equal(clampAv(9999), 500);
  assert.equal(clampAv('x'), 0);
  assert.equal(clampAv(undefined), 0);
  assert.equal(stepAv(0, -1), 0);
  assert.equal(stepAv(0, 1), 50);
  assert.equal(stepAv(500, 1), 500);
  assert.equal(stepAv(250, -1), 200);
  assert.equal(pickAv(150, '300'), 150); // server wins
  assert.equal(pickAv(undefined, '300'), 300);
  assert.equal(pickAv(25, null), 0); // bad server value, no local
  assert.equal(pickAv(null, ''), 0);
  assert.equal(avKey('ArrowRight', 100), 150);
  assert.equal(avKey('ArrowLeft', 100), 50);
  assert.equal(avKey('Home', 300), 0);
  assert.equal(avKey('ArrowUp', 100), null); // Up / Down leave the slider
});

test('night.js graph: offset 0 makes nothing; offset adds a DelayNode; both off wires straight', async () => {
  let made = 0;
  let delays = 0;
  const param = () => ({ value: 0 });
  const dest = { name: 'dest' };
  class Ctx {
    state = 'running';
    destination = dest;
    constructor() {
      made++;
    }
    resume() {
      return Promise.resolve();
    }
    createMediaElementSource() {
      const s = { to: null, connect: (n) => ((s.to = n), n), disconnect: () => (s.to = null) };
      return s;
    }
    createDynamicsCompressor() {
      return { threshold: param(), knee: param(), ratio: param(), attack: param(), release: param(), connect: (g) => g };
    }
    createGain() {
      const g = { gain: param(), to: null, connect: (d) => ((g.to = d), d), disconnect: () => (g.to = null) };
      return g;
    }
    createDelay(max) {
      delays++;
      assert.equal(max, 1);
      return { delayTime: param(), connect() {} };
    }
  }
  globalThis.AudioContext = Ctx;
  globalThis.document = { hidden: false, addEventListener() {} };
  globalThis.addEventListener = () => {};
  const n = await import('./night.js?f2');
  const v = {};
  assert.equal(n.setAv(v, 0), true);
  assert.equal(made, 0); // no WebAudio at all for 0
  assert.equal(n.avOf(v), 0);
  assert.equal(n.setAv(v, 230), true); // clamped to a step
  assert.equal(n.avOf(v), 250);
  assert.equal(delays, 1);
  n.setNight(v, 'night'); // compressor then delay
  assert.equal(n.nightOf(v), 'night');
  n.setAv(v, 0);
  assert.equal(n.avOf(v), 0);
  n.setNight(v, 'off');
  assert.equal(n.nightOf(v), 'off');
  assert.equal(delays, 1); // one delay node, reused
  const w = {};
  n.setNight(w, 'off');
  assert.equal(made, 1); // still one context, nothing for w
  delete globalThis.AudioContext;
  delete globalThis.document;
  delete globalThis.addEventListener;
});

test('A/V offset sources: start loads the graph only when needed, Toolbox slider + reset, prefs saved', () => {
  const np = src('./nightpref.js');
  assert.match(np, /if \(p === 'off' && !ms && !mod\) return;/);
  assert.match(np, /m\.setAv\(v, ms\)/);
  assert.match(np, /putPref\('avOffsetMs', ms\)/);
  const tb = src('./Toolbox.svelte');
  assert.match(tb, /role="slider"/);
  assert.match(tb, /onkeydown=\{avKeydown\}/);
  assert.match(tb, /pickAvMs\(0\)/);
  assert.match(tb, /e\.stopPropagation\(\);\n    if \(n !== av\) pickAvMs\(n\);/);
});

// ---------- 2 reorder ----------
const ch = (id, uuid, number = id) => ({ id, uuid, number, name: 'c' + id });
const L = [ch(1, 'u1'), ch(2, 'u2'), ch(3, 'u3'), ch(4, 'u4')];

test('chorder: keys, apply order (rest after in default order), stale kept', async () => {
  const { orderKey, applyOrder } = await import('./chorder.js');
  const colls = [{ id: 7, name: 'Sports HD' }];
  assert.equal(orderKey('fav', colls), 'fav');
  assert.equal(orderKey('c:7', colls), 'n:sports hd');
  assert.equal(orderKey('c:8', colls), null);
  assert.equal(orderKey(null, colls), null);
  assert.equal(orderKey(12, colls), null);
  assert.equal(applyOrder(L, null), L); // nothing stored: same array
  assert.equal(applyOrder(L, []), L);
  assert.deepEqual(applyOrder(L, ['u3', 'gone', 'u1']).map((c) => c.id), [3, 1, 2, 4]);
});

test('chorder: moveIn, withOrder, renameKey', async () => {
  const { moveIn, withOrder, renameKey } = await import('./chorder.js');
  const shown = ['u1', 'u2', 'u3'];
  assert.deepEqual(moveIn(null, shown, 'u2', -1), ['u2', 'u1', 'u3']);
  assert.deepEqual(moveIn(['u3', 'gone', 'u1', 'u2'], ['u3', 'u1', 'u2'], 'u1', 1), ['u3', 'u2', 'u1', 'gone']); // stale kept
  assert.equal(moveIn(null, shown, 'u1', -1), null); // top
  assert.equal(moveIn(null, shown, 'u3', 1), null); // bottom
  assert.equal(moveIn(null, shown, 'zz', 1), null);
  assert.deepEqual(withOrder({ fav: ['a'] }, 'n:x', ['b']), { fav: ['a'], 'n:x': ['b'] });
  assert.deepEqual(withOrder({ fav: ['a'] }, 'fav', []), {}); // reset = default order
  assert.deepEqual(renameKey({ 'n:a': ['u'] }, 'n:a', 'n:b'), { 'n:b': ['u'] });
  assert.deepEqual(renameKey({ 'n:a': ['u'] }, 'n:a', null), {});
  const m = { fav: ['u'] };
  assert.equal(renameKey(m, 'n:zz', 'n:b'), m);
});

test('chorder: grab keys (TV: OK grabs, Up / Down move, Back drops)', async () => {
  const { grabKey } = await import('./chorder.js');
  assert.equal(grabKey('ArrowUp'), -1);
  assert.equal(grabKey('ArrowDown'), 1);
  assert.equal(grabKey('Escape'), 'drop');
  assert.equal(grabKey('GoBack'), 'drop');
  assert.equal(grabKey('ArrowLeft'), null);
  assert.equal(grabKey('Enter'), null); // OK = the button click (toggles)
});

// ---------- 3 last watched ----------
test('chorder: Last watched sort, seen map, arrange precedence', async () => {
  const { lastSort, seenPush, seenRead, arrange, okSort } = await import('./chorder.js');
  assert.deepEqual(lastSort(L, { 3: 50, 1: 90 }).map((c) => c.id), [1, 3, 2, 4]); // never watched after, in order
  assert.equal(lastSort(L, null), L);
  let s = {};
  for (let i = 1; i <= 5; i++) s = seenPush(s, i, i * 10, 3);
  assert.deepEqual(Object.keys(s).sort(), ['3', '4', '5']); // oldest dropped
  assert.equal(seenPush(s, null, 1), s);
  assert.deepEqual(seenRead(null, [{ id: 9 }, { id: 4 }], 10000), { 9: 9000, 4: 8000 }); // seeded from Recent
  assert.deepEqual(seenRead({ 2: 5, x: 'bad' }, []), { 2: 5 });
  assert.equal(okSort('last'), 'last');
  assert.equal(okSort('x'), 'num');
  const ctx = { sort: 'num', ord: { fav: ['u4', 'u2'] }, colls: [], seen: null };
  assert.deepEqual(arrange(L, 'fav', ctx).map((c) => c.id), [4, 2, 1, 3]);
  assert.equal(arrange(L, null, ctx), L); // All keeps its default order with sort Number
  assert.equal(arrange(L, 'fav', null), L);
  const last = { ...ctx, sort: 'last', seen: { 3: 5 } };
  assert.deepEqual(arrange(L, 'fav', last).map((c) => c.id), [3, 1, 2, 4]); // Last watched wins
  assert.deepEqual(arrange(L, null, last).map((c) => c.id), [3, 1, 2, 4]); // and works for All
});

test('chanlist: listOf follows arr, Recent stays newest first', async () => {
  const { listCtx, listOf, REC } = await import('./chanlist.js');
  const arr = { sort: 'num', ord: { fav: ['u3', 'u1'] }, colls: [], seen: null };
  const ctx = listCtx(L, [], [1, 3], [], [{ id: 2 }, { id: 4 }], arr);
  assert.deepEqual(listOf('fav', ctx).map((c) => c.id), [3, 1]);
  assert.deepEqual(listOf(REC, ctx).map((c) => c.id), [2, 4]);
  const plain = listCtx(L, [], [1, 3], [], []);
  assert.deepEqual(listOf('fav', plain).map((c) => c.id), [1, 3]); // no arr: unchanged
});

test('reorder / sort sources: guide + list + settings wired, snapshot of seen times', () => {
  const g = src('./Guide.svelte');
  assert.match(g, /return arrange\(\n      D\.channels\.filter/);
  assert.match(g, /seen: sort === 'last' \? untrack\(seenMap\) : null/);
  assert.match(g, /setChSort\(CO\.sort === 'last' \? 'num' : 'last'\)/);
  const cl = src('./ChanList.svelte');
  assert.match(cl, /listCtx\(D\.channels, D\.groups, D\.favs, D\.colls, shownRecent\(\), arr\)/);
  const cs = src('./ChanCollSettings.svelte');
  assert.match(cs, /data-grab=\{id\}/);
  assert.match(cs, /moveOrderKey\(keyOf\(was\), keyOf\(now\)\)/);
  assert.match(cs, /moveOrderKey\(keyOf\(was\), null\)/);
  assert.match(cs, /saveOrder\(FAV, \[\]\)/);
  assert.match(src('./recent.svelte.js'), /seenPush\(seenMap\(\), ch\.id, Date\.now\(\)\)/);
});

// ---------- 4 number entry + text size ----------
function fakeTimers() {
  const q = new Map();
  let id = 0;
  return {
    set: (f, ms) => (q.set(++id, { f, ms }), id),
    clear: (i) => q.delete(i),
    run() {
      const all = [...q.entries()];
      q.clear();
      for (const [, t] of all) t.f();
    },
    size: () => q.size,
  };
}

test('numentry: digits gather, commit after the wait or Enter, Esc cancels, typing / busy pass', async () => {
  const { numEntry, WAIT } = await import('./numentry.js');
  assert.equal(WAIT, 1500);
  const tm = fakeTimers();
  const shown = [];
  const went = [];
  let busy = false;
  let ready = true;
  const N = numEntry({
    list: () => [ch(7, 'a', '7'), ch(12, 'b', '12'), ch(101, 'c', '101')],
    ready: () => ready,
    go: (c) => went.push(c.id),
    show: (buf, c) => shown.push([buf, c?.id ?? null]),
    hide: () => shown.push('hide'),
    busy: () => busy,
    timers: tm,
  });
  const k = (key, o = {}) => N.keydown({ key, ...o });
  assert.equal(k('1'), true);
  assert.equal(k('2'), true);
  assert.deepEqual(shown.at(-1), ['12', 12]);
  tm.run(); // 1.5 s later
  assert.deepEqual(went, [12]);
  assert.equal(shown.at(-1), 'hide');
  assert.equal(N.buf, '');
  k('0');
  k('7');
  assert.equal(k('Enter'), true); // "07" = 7, now
  assert.deepEqual(went, [12, 7]);
  k('9');
  assert.equal(k('Escape'), true);
  assert.equal(N.buf, '');
  tm.run();
  assert.deepEqual(went, [12, 7]); // cancelled: nothing
  assert.equal(k('Enter'), false); // nothing typed: Enter passes
  assert.equal(N.keydown({ key: '5' }, true), false); // typing in a field
  busy = true;
  assert.equal(k('5'), false); // dialog / multiview
  busy = false;
  assert.equal(k('5', { ctrlKey: true }), false);
  ready = false;
  k('1');
  k('0');
  k('1');
  tm.run(); // list not loaded: waits
  assert.deepEqual(went, [12, 7]);
  ready = true;
  tm.run();
  assert.deepEqual(went, [12, 7, 101]);
  k('4');
  k('4');
  tm.run(); // no channel 44: nothing plays
  assert.deepEqual(went, [12, 7, 101]);
});

test('numentry sources: TV and web share it; web skips multiview + typing; tvnav-core re-exports', () => {
  assert.match(src('./tvnum.js'), /numEntry\(\{/);
  const g = src('./Guide.svelte');
  assert.match(g, /const N = numEntry\(\{/);
  assert.match(g, /busy: \(\) => P\.layout > 1 \|\|/);
  assert.match(g, /if \(TV\) return;\n    const pad = numPad\('webnumpad'/);
  assert.match(src('./tvnav-core.js'), /export \{ numKey, numPush, numFind \} from '\.\/chnum\.js';/);
  assert.doesNotMatch(src('./numentry.js'), /tvnav/);
});

test('textscale: same four steps as the TV, m = 16 px untouched, apply', async () => {
  const { webText, pickText, applyText, SIZES } = await import('./textscale.js');
  const { TVTEXT } = await import('./tv.js');
  assert.deepEqual(SIZES, Object.keys(TVTEXT));
  assert.equal(webText('m'), 16);
  assert.equal(webText('s'), 14.6);
  assert.equal(webText('l'), 17.4);
  assert.equal(webText('xl'), 19.2);
  assert.equal(webText('zz'), 16);
  assert.equal(pickText('l', 's'), 'l');
  assert.equal(pickText(undefined, 's'), 's');
  assert.equal(pickText('q', 'q'), 'm');
  const el = { style: { fontSize: '' } };
  applyText('xl', el);
  assert.equal(el.style.fontSize, '19.2px');
  applyText('m', el);
  assert.equal(el.style.fontSize, '');
  const m = src('./main.js');
  assert.match(m, /startText\(\);\n    mount\(App/);
  assert.match(src('./Settings.svelte'), /saveText\(\(webTxt = e\.currentTarget\.value\)\)/);
});

// ---------- 5 audio only ----------
test('audioonly: level choice, apply, progress, image', async () => {
  const { aoLevel, aoApply, aoProgress, aoImg, aoRead } = await import('./audioonly.js');
  assert.equal(aoLevel([{ bitrate: 5e6 }]), -1); // single level: nothing to switch
  assert.equal(aoLevel(null), -1);
  assert.equal(aoLevel([{ bitrate: 5e6, videoCodec: 'avc1' }, { bitrate: 2e6, videoCodec: 'avc1' }, { bitrate: 3e6 }]), 1);
  assert.equal(aoLevel([{ bitrate: 5e6, videoCodec: 'avc1', width: 1920 }, { bitrate: 128e3, audioCodec: 'mp4a' }]), 1);
  const h = { levels: [{ bitrate: 5e6 }, { bitrate: 1e6 }], nextLevel: -1 };
  assert.equal(aoApply(h, true), 'level');
  assert.equal(h.nextLevel, 1);
  assert.equal(aoApply(h, false), 'auto');
  assert.equal(h.nextLevel, -1);
  assert.equal(aoApply({ levels: [{}] }, true), 'none');
  assert.equal(aoApply(null, true), 'none');
  assert.equal(aoProgress(30, 120), 0.25);
  assert.equal(aoProgress(200, 120), 1);
  assert.equal(aoProgress(5, 0), null);
  assert.equal(aoImg(42), '/api/vod/poster/42');
  assert.equal(aoImg('/api/logo/3'), '/api/logo/3');
  assert.equal(aoImg(null), null);
  assert.equal(aoRead('1'), true);
  assert.equal(aoRead(null), false);
});

test('audio only sources: session only, both players, card lazy, video hidden', () => {
  const s = src('./audioonly.svelte.js');
  assert.match(s, /sessionStorage/);
  assert.doesNotMatch(s, /putPref|localStorage/); // never per profile
  const p = src('./Player.svelte');
  assert.match(p, /class:aohide=\{act && AO\.on && t\.ch\}/);
  assert.match(p, /import\('\.\/AudioOnly\.svelte'\)/);
  const v = src('./VodPlayer.svelte');
  assert.match(v, /class:aohide=\{AO\.on\}/);
  assert.match(v, /aoRegister\(\(\) => hls\)/);
  assert.match(v, /MANIFEST_PARSED, \(\) => aoStart\(h\)/);
  assert.match(src('./player.svelte.js'), /i === P\.active && aoStart\(h\)/);
  assert.match(src('./Toolbox.svelte'), /setAudioOnly\(!AO\.on\)/);
  assert.match(src('./AudioOnly.svelte'), /setInterval\(tick, 1000\)/);
});

test('prefs: one shared PUT helper, keys match the server', () => {
  const pp = src('./prefput.js');
  assert.match(pp, /\/api\/profiles\/prefs/);
  const py = readFileSync(new URL('../../backend/zapp/profiles.py', import.meta.url), 'utf8');
  for (const k of ['avOffsetMs', 'webText', 'chanOrder', 'night']) assert.match(py, new RegExp(`"${k}"`), k);
});
