import { test, mock } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { NativeVideo, npVer, engineWhy, useNative, mapTracks, syncTracks, cueAt, cueWait } from './nativeplay.js';
import { setSubDelay, subsFile } from './subfeed.js';
import { engText, infoRows } from './toolbox.js';

// dev120 (F9 S3b): APK 0.8.1 additions (wiki zapp-f9-media3-plan "S3b bridge contract")
const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');
const EN = JSON.parse(src('./locales/en.json'));
const t = (k, p = {}) => String(k.split('.').reduce((o, x) => o?.[x], EN) ?? k).replace(/\{(\w+)\}/g, (_, x) => p[x] ?? '');

function fakeApp(ver) {
  const sent = [];
  const app = { sent, np: (j) => (sent.push(JSON.parse(j)), '{"ok":true}'), caps: () => '{"cap":"v:h264"}', cmds: () => sent.map((c) => c.cmd) };
  if (ver != null) app.npVer = () => ver;
  return app;
}
function el(tag) {
  const e = { tag, kids: [], style: {}, className: '', textContent: '', parent: null };
  e.appendChild = (k) => (e.kids.push(k), (k.parent = e), k);
  Object.defineProperty(e, 'firstChild', { get: () => e.kids[0] });
  e.after = (k) => ((k.parent = e.parent), e.parent.kids.push(k));
  e.remove = () => e.parent && (e.parent.kids = e.parent.kids.filter((x) => x !== e));
  return e;
}
function fakeDoc() {
  const cls = new Set();
  const stage = el('div');
  const video = stage.appendChild(el('video'));
  const body = el('body');
  return {
    cls, stage, body, head: el('head'), createElement: el,
    querySelector: (q) => (q === '.vp.full .stage video' ? video : null),
    documentElement: { classList: { add: (c) => cls.add(c), remove: (c) => cls.delete(c) } },
    sub: () => stage.kids.find((k) => k.className === 'npsub'),
  };
}
function rig(app = fakeApp(2)) {
  let now = 1000;
  let wall = 1764700000000;
  const win = {};
  const doc = fakeDoc();
  const v = new NativeVideo(app, { now: () => now, wall: () => wall, doc, win });
  const ev = (o) => win.zappNP.ev(JSON.stringify({ id: v.id, at: wall, ...o }));
  return { v, app, doc, ev, tick: (ms) => ((now += ms), (wall += ms)) };
}
const flush = () => new Promise((f) => setImmediate(f));

test('npVer: ZappApp.npVer() int >= 2, else 1', () => {
  assert.equal(npVer(fakeApp()), 1);
  assert.equal(npVer(fakeApp(2)), 2);
  assert.equal(npVer(fakeApp(3)), 3);
  assert.equal(npVer(fakeApp('2')), 1);
  assert.equal(npVer({ npVer: () => { throw new Error('x'); } }), 1);
  assert.equal(npVer(null), 1);
});

test('engine gate matrix: npVer 2 lets subtitles + audio only through, night / A/V / plan / full still web', () => {
  const info = { native: { ok: true, mode: 'direct' } };
  const rows = [
    // [opts, ver1 why, ver2 why]
    [{ info }, '', ''],
    [{ info, sub: 0 }, 'sub', ''],
    [{ info, ao: true }, 'ao', ''],
    [{ info, sub: 2, ao: true }, 'sub', ''],
    [{ info, night: 'night' }, 'night', 'night'],
    [{ info, night: 'off', av: 120 }, 'av', 'av'],
    [{ info, full: false }, 'full', 'full'],
    [{ info: { native: { ok: false } } }, 'plan', 'plan'],
    [{ info: {} }, 'plan', 'plan'],
    [{ info, sub: 0, night: 'subtle' }, 'night', 'night'],
  ];
  for (const [o, w1, w2] of rows) {
    assert.equal(engineWhy({ ...o, ver: 1 }), w1, JSON.stringify(o));
    assert.equal(engineWhy(o), w1, 'default ver = 1 (S3a)'); // no ver = APK 0.8.0 rules
    assert.equal(engineWhy({ ...o, ver: 2 }), w2, JSON.stringify(o));
    assert.equal(useNative({ ...o, ver: 2 }), !w2);
  }
});

test('mapTracks: type + count + language (639-2 B/T <-> 639-1, "" / und = any)', () => {
  const probe = { audio: [{ lang: 'eng' }, { lang: 'ger' }], subs: [{ lang: 'deu' }, { lang: 'por' }, { lang: '' }] };
  const exo = { audio: [{ lang: 'en' }, { lang: 'de' }], text: [{ lang: 'de' }, { lang: 'pt-br' }, { lang: 'fr' }] };
  assert.deepEqual(mapTracks(probe, exo), { audio: true, text: true });
  assert.deepEqual(mapTracks(probe, { ...exo, text: exo.text.slice(0, 2) }), { audio: true, text: false }); // count
  assert.deepEqual(mapTracks(probe, { ...exo, audio: [{ lang: 'de' }, { lang: 'en' }] }), { audio: false, text: true }); // order
  assert.deepEqual(mapTracks({ audio: [{ lang: 'und' }], subs: [] }, { audio: [{ lang: 'ja' }], text: [] }), { audio: true, text: true });
  assert.deepEqual(mapTracks({ audio: [{ lang: 'fre' }] }, { audio: [{ lang: 'fr' }], text: [] }), { audio: true, text: true });
  assert.deepEqual(mapTracks(null, { audio: [], text: [] }), { audio: true, text: true });
  assert.deepEqual(mapTracks(probe, null), { audio: false, text: false });
});

function trOf(audio, subs, aud = 0, sub = -1) {
  return { audio, subs, aud, sub, xa: false, xt: false };
}
const A = (lang, sel = false) => ({ lang, label: '', mime: 'audio/eac3', ch: 6, def: false, sel, ok: true });
const T = (lang, sel = false, extra = {}) => ({ lang, label: '', mime: 'application/x-subrip', def: false, forced: false, sel, ok: true, ...extra });

test('syncTracks: mapped -> corrects the app only when its selection differs, each value once', () => {
  const sent = [];
  const last = {};
  const f = { pick: (k, i) => (last[k] === i ? 0 : ((last[k] = i), sent.push([k, i]))) };
  const probe = { audio: [{ i: 0, lang: 'eng' }, { i: 1, lang: 'ger' }], subs: [{ i: 0, lang: 'eng', text: true }, { i: 1, lang: 'ger', text: false }] };
  const tr = trOf(probe.audio, [...probe.subs, { online: 'o1', lang: 'en' }], 1, 1);
  syncTracks(tr, f, probe, { audio: [A('en', true), A('de')], text: [T('en', true), T('de', false, { mime: 'application/pgs' })] });
  assert.deepEqual(sent, [['audio', 1], ['text', 1]]);
  assert.equal(tr.xa || tr.xt, false); // probe lists kept
  syncTracks(tr, f, probe, { audio: [A('en', true), A('de')], text: [T('en', true), T('de')] }); // stale tracks: nothing again
  assert.equal(sent.length, 2);
  syncTracks(tr, f, probe, { audio: [A('en'), A('de', true)], text: [T('en'), T('de', true)] }); // corrected: quiet
  assert.equal(sent.length, 2);
  tr.sub = 2; // online sidecar: the app's own text goes off
  syncTracks(tr, f, probe, { audio: [A('en'), A('de', true)], text: [T('en'), T('de', true)] });
  assert.deepEqual(sent.at(-1), ['text', null]);
});

test('syncTracks: no map -> the menus use the app list for this play (pick by language, online ones kept)', () => {
  const sent = [];
  const f = { pick: (k, i) => sent.push([k, i]) };
  const probe = { audio: [{ i: 0, lang: 'eng' }], subs: [{ i: 0, lang: 'eng', text: true }, { i: 1, lang: 'ger', text: true }] };
  const on = { online: 'o1', lang: 'fr', text: true };
  const tr = trOf(probe.audio, [...probe.subs, on], 0, 1); // German picked
  const exo = { audio: [A('ja', true), A('en')], text: [T('en'), T('', false, { ok: false }), T('de'), T('en', false, { forced: true })] };
  syncTracks(tr, f, probe, exo);
  assert.equal(tr.xa && tr.xt, true);
  assert.deepEqual(tr.audio.map((a) => [a.i, a.lang, a.codec, a.channels]), [[0, 'ja', 'eac3', 6], [1, 'en', 'eac3', 6]]);
  assert.equal(tr.aud, 1); // English as picked before
  assert.deepEqual(tr.subs.map((s) => s.i ?? s.online), [0, 2, 3, 'o1']); // unsupported one left out, online kept
  assert.equal(tr.subs[tr.sub].lang, 'de');
  assert.deepEqual(sent, [['audio', 1], ['text', 2]]);
  // later tracks events keep the user's Exo pick (by Exo index)
  tr.sub = 2; // forced English
  syncTracks(tr, f, probe, { ...exo, text: exo.text.map((x, i) => ({ ...x, sel: i === 2 })) });
  assert.equal(tr.subs[tr.sub].i, 3);
  assert.deepEqual(sent.at(-1), ['text', 3]);
  // online pick stays online through a rebuild
  tr.sub = tr.subs.indexOf(on);
  syncTracks(tr, f, probe, exo);
  assert.equal(tr.subs[tr.sub], on);
});

test('cue timing: text at t, next boundary, timer wait at the clock rate', () => {
  const cues = [{ startTime: 1, endTime: 3, text: '<i>Hi</i> &amp; bye' }, { startTime: 2, endTime: 4, text: 'two' }, { startTime: 10, endTime: 12, text: 'later' }];
  assert.deepEqual(cueAt(cues, 0), { text: '', next: 1 });
  assert.deepEqual(cueAt(cues, 1.5), { text: 'Hi & bye', next: 2 });
  assert.deepEqual(cueAt(cues, 2.5), { text: 'Hi & bye\ntwo', next: 3 });
  assert.deepEqual(cueAt(cues, 5), { text: '', next: 10 });
  assert.deepEqual(cueAt(cues, 13), { text: '', next: Infinity });
  assert.equal(cueWait(Infinity, 1), -1);
  assert.equal(cueWait(3, 2.5), 515);
  assert.equal(cueWait(3, 2.5, 2), 265);
  assert.equal(cueWait(2.5, 2.5), 20); // never a 0 ms spin
});

test('sidecar layer: one timer to the next boundary, hidden after, paused = no timer, delay re-times', async () => {
  mock.timers.enable({ apis: ['setTimeout'] });
  try {
    const { v, doc, ev, tick } = rig();
    v.open({ path: '/api/vod/movies/5/play?mode=auto', fmt: 'hls' });
    const tt = v.addTextTrack('subtitles', 'Zapp', '');
    assert.equal(v.addTextTrack(), tt); // one layer per facade
    tt.mode = 'showing';
    tt.addCue({ startTime: 2, endTime: 4, text: 'Hello' });
    tt.addCue({ startTime: 6, endTime: 7, text: 'Two' });
    await flush();
    assert.equal(doc.sub(), undefined); // nothing shown yet, no element made
    ev({ ev: 'playing' });
    ev({ ev: 'pos', pos: 1000, dur: 60000, rate: 1 });
    await flush();
    tick(1100);
    mock.timers.tick(1100); // boundary 2 s: one timer
    assert.equal(doc.sub().kids[0].textContent, 'Hello');
    assert.equal(doc.sub().style.display, '');
    tick(2100);
    mock.timers.tick(2100);
    assert.equal(doc.sub().style.display, 'none'); // hidden at 4 s
    ev({ ev: 'paused' });
    await flush();
    tick(10000);
    mock.timers.tick(10000); // paused: no timer, nothing changes
    assert.equal(doc.sub().style.display, 'none');
    v.currentTime = 6.5; // seek into the second cue
    await flush();
    assert.equal(doc.sub().kids[0].textContent, 'Two');
    v.stop();
    assert.equal(doc.sub(), undefined); // layer removed with native play
  } finally {
    mock.timers.reset();
  }
});

test('sidecar layer: subfeed.js file cues + delay (+-10 s) on the facade', async () => {
  const { v, doc, ev } = rig();
  globalThis.VTTCue = class {
    constructor(s, e, x) {
      this.startTime = s;
      this.endTime = e;
      this.text = x;
    }
  };
  const f0 = globalThis.fetch;
  globalThis.fetch = async () => ({ ok: true, text: async () => 'WEBVTT\n\n00:00:10.000 --> 00:00:12.000\nOnline line\n' });
  try {
    v.open({ path: '/api/vod/movies/5/play?mode=auto', fmt: 'file' });
    ev({ ev: 'pos', pos: 10500, dur: 60000, rate: 1 });
    const stop = subsFile(v, '/api/vod/movies/5/osubs/x.vtt');
    await flush();
    await flush();
    assert.equal(doc.sub().kids[0].textContent, 'Online line');
    assert.equal(setSubDelay(v, 1), 1); // later by 1 s: 11..13, at 10.5 nothing
    await flush();
    assert.equal(doc.sub().style.display, 'none');
    assert.equal(setSubDelay(v, -0.75), -0.75);
    await flush();
    assert.equal(doc.sub().kids[0].textContent, 'Online line');
    stop();
    await flush();
    assert.equal(doc.sub().style.display, 'none');
    v.stop();
  } finally {
    globalThis.fetch = f0;
    delete globalThis.VTTCue;
  }
});

test('facade S3b: open audio/text/rep/video off, pick + videoOff once per value, buf, mode, tracks', () => {
  const { v, app, ev } = rig();
  const ok = v.open({ path: '/api/vod/episodes/9/play?mode=auto&v=ab&cap=x', kind: 'episode', fmt: 'file', audio: 1, text: 0, rep: { kind: 'episode', id: 9, sid: 4 }, vOff: true });
  assert.equal(ok, true);
  const o = app.sent[0];
  assert.deepEqual([o.audio, o.text, o.rep], [1, 0, { kind: 'episode', id: 9, sid: 4 }]);
  assert.deepEqual(app.sent[1], { cmd: 'video', off: true });
  v.pick('text', 0); // already asked by open
  v.pick('audio', 1);
  assert.equal(app.sent.length, 2);
  v.pick('text', null);
  v.pick('text', null);
  v.pick('audio', 0);
  assert.deepEqual(app.sent.slice(2), [{ cmd: 'text', i: null }, { cmd: 'audio', i: 0 }]);
  v.videoOff(true);
  v.videoOff(false);
  v.videoOff(false);
  assert.deepEqual(app.sent.at(-1), { cmd: 'video', off: false });
  assert.equal(app.sent.length, 5);
  // rep shape: bad = null
  for (const rep of [{ kind: 'dvr', id: 1 }, { kind: 'movie', id: 0 }, { kind: 'movie', id: 1.5 }, 'x', null])
    v.open({ path: '/api/vod/movies/1/play', rep }), assert.equal(app.sent.filter((c) => c.cmd === 'open').at(-1).rep, null, JSON.stringify(rep));
  v.open({ path: '/api/vod/movies/1/play', rep: { kind: 'movie', id: 1, sid: 'x' } });
  assert.deepEqual(app.sent.at(-1).rep, { kind: 'movie', id: 1, sid: null });
  // buffer: pos.buf (absolute ms)
  ev({ ev: 'pos', pos: 10000, dur: 60000, rate: 1, buf: 25000 });
  assert.equal(v.buffered.end(0) - v.currentTime, 15);
  ev({ ev: 'pos', pos: 30000, dur: 60000, rate: 1, buf: -1 });
  assert.equal(v.buffered.end(0), v.currentTime);
  ev({ ev: 'mode', fps: 23.976, hdr: 'hdr10', audio: 'pass:eac3', vcodec: 'video/hevc', acodec: 'audio/eac3', dec: 'c2.x.hevc.decoder', adec: '' });
  assert.deepEqual(v.mode, { fps: 23.976, hdr: 'hdr10', audio: 'pass:eac3', vcodec: 'video/hevc', acodec: 'audio/eac3', dec: 'c2.x.hevc.decoder', adec: '', fx: '', afr: '', hout: '' }); // dev124: hout appended
  let n = 0;
  v.addEventListener('tracks', () => n++);
  ev({ ev: 'tracks', audio: [A('en', true)], text: [T('en')] });
  assert.equal(n, 1);
  assert.equal(v.tracks.text[0].mime, 'application/x-subrip');
  v.stop();
});

test('facade: a reopen after the app stopped keeps picks and audio only', () => {
  const { v, app, ev } = rig();
  v.open({ path: '/api/vod/movies/5/play', fmt: 'file', audio: 0, text: null });
  ev({ ev: 'playing' });
  v.pick('text', 2);
  v.videoOff(true);
  ev({ ev: 'stopped', why: 'app' });
  v.play();
  const reo = app.sent.filter((c) => c.cmd === 'open').at(-1);
  assert.equal(reo.text, 2);
  assert.deepEqual(app.sent.at(-1), { cmd: 'video', off: true });
  v.stop();
});

test('engine line strings (toolbox) + mode rows', () => {
  assert.equal(engText(null, t), '');
  assert.equal(engText({ n: true, why: '', arg: 'direct' }, t), 'Native player · direct');
  assert.equal(engText({ n: false, why: 'sub', arg: '' }, t), 'Web player · subtitle (TV app too old)');
  // dev121: night / A/V reasons say the web player is used
  assert.equal(engText({ n: false, why: 'night' }, t), 'Web player · night mode (TV app too old)');
  assert.equal(engText({ n: false, why: 'av' }, t), 'Web player · A/V delay (TV app too old)');
  assert.equal(engText({ n: false, why: 'full' }, t), 'Web player · not full screen');
  assert.equal(engText({ n: false, why: 'plan', arg: 'video_av1' }, t), 'Web player · server plan not ok: video_av1');
  assert.equal(engText({ n: false, why: 'err', arg: 'decoder' }, t), 'Web player · fallback after error decoder');
  assert.equal(engText({ n: false, why: 'off' }, t), 'Web player · native off on this TV');
  assert.equal(engText({ n: false, why: 'ao' }, t), 'Web player · audio only (TV app too old)');
  for (const w of ['sub', 'ao', 'night', 'av', 'full', 'plan', 'err', 'off', 'mode', 'cap']) assert.ok(EN.tools.eng.why[w], w);
  const rows = infoRows({ eng: 'Native player · direct', np: { fps: 23.976, hdr: 'hdr10', audio: 'pass:eac3', vcodec: 'video/hevc', acodec: 'audio/eac3', dec: 'c2.x.hevc.decoder', adec: '' } });
  assert.deepEqual(rows.slice(0, 3), [['eng', 'Native player · direct'], ['npv', '23.976 fps · HDR10 · video/hevc · c2.x.hevc.decoder'], ['npa', 'pass:eac3 · audio/eac3']]);
  assert.deepEqual(infoRows({}), []); // web: no new rows
  for (const k of ['eng', 'npv', 'npa']) assert.ok(EN.tools.row[k], k);
});

test('VodPlayer / VodTracks / Toolbox wiring (S3b)', () => {
  const s = src('./VodPlayer.svelte');
  assert.match(s, /npm\.engineWhy\(\{ info, full, sub: tr\.sub, night: nightPref\(\), av: avPref\(\), ao: AO\.on, ver: npm\.npVer\(\) \}\)/);
  assert.match(s, /tr\.native\(f, ver, plan === 'direct' && !ss\);\n\s*const use = ss \? 'remux' : tr\.mode\(plan\);/);
  assert.match(s, /\.\.\.tr\.npOpen\(\), rep, vOff: AO\.on && ver >= 2/);
  assert.match(s, /const rep = \{ kind: rkind, id: \+id, sid: info\.series \?\? null \};/);
  assert.match(s, /tracks: \(\) => tr\.nd && npm\.syncTracks\(tr, nv, info\?\.tracks, nv\.tracks\)/);
  assert.match(s, /tr\.attach\(f, use\);/); // sidecar / online subtitles on the facade layer
  assert.match(s, /tr\.native\(\); \/\/ web lists again/); // teardown
  assert.match(s, /npm\.npVer\(\) >= 2 \? nv\.videoOff\(on\) : on && toWeb\(true, 'ao'\)/);
  const r = src('./vodtracks.svelte.js');
  assert.match(r, /mode\(use\) \{\n\s*if \(this\.nd\) return use;/); // no remux for tracks in native direct
  assert.match(r, /q\(\) \{\n\s*if \(this\.nd\) return '';/); // no a= in native direct
  assert.match(r, /if \(this\.nd\) return this\.np\.pick\('audio'/);
  assert.match(r, /if \(this\.np1 && k >= 0\) return restart\(\);/);
  assert.match(r, /if \(this\.nd\) this\.np\.pick\('text', s && !s\.online \? s\.i : null\);/);
  const b = src('./Toolbox.svelte');
  assert.match(b, /const sv = \(\) => vod\?\.np\?\.\(\) \|\| video\(\);/);
  assert.match(b, /eng: engText\(e, t\),\n\s*np: f\?\.mode,/);
  assert.match(b, /toWeb\('night'\)/); // dev125: toWeb = vod.web (VOD) or the live facade's web
  assert.match(b, /toWeb\('av'\)/);
  assert.match(b, /const toWeb = \(w\) => \(vod \? vod\.web\(w\)/);
  // web bundle: nativeplay.js still only a dynamic import
  for (const f of ['./main.js', './App.svelte', './VodPlayer.svelte', './Toolbox.svelte', './vodtracks.svelte.js', './subfeed.js'])
    assert.doesNotMatch(src(f), /import [^(]*from '\.\/nativeplay\.js'/, f);
});
