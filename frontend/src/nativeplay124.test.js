import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { NativeVideo } from './nativeplay.js';
import { hdrText, infoRows } from './toolbox.js';

// dev124 (APK 0.8.5 = npVer 6): toolbox HDR row from info.native (hdr_src / hdr_out / hdr_warn) + mode.hout
const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');
const EN = JSON.parse(src('./locales/en.json'));
const get = (k) => k.split('.').reduce((o, x) => o?.[x], EN);
const t = (k, p = {}) => String(get(k) ?? k).replace(/\{(\w+)\}/g, (_, x) => p[x] ?? '');

function rig() {
  const app = { np: () => '{"ok":true}', npVer: () => 6 };
  const win = {};
  const v = new NativeVideo(app, { now: () => 1000, wall: () => 1764700000000, doc: null, win });
  const ev = (o) => win.zappNP.ev(JSON.stringify({ id: v.id, ...o }));
  return { v, ev };
}
const M = { fps: 24, hdr: 'hdr10', audio: 'pcm', vcodec: '', acodec: '', dec: '', adec: '', fx: '', afr: '' };

test('mode.hout read from the app (missing / bad = "")', () => {
  const { v, ev } = rig();
  v.open({ path: '/api/vod/movies/1/play?mode=direct', fmt: 'file' });
  ev({ ev: 'mode', ...M, hout: 'tonemap' });
  assert.equal(v.mode.hout, 'tonemap');
  ev({ ev: 'mode', ...M });
  assert.equal(v.mode.hout, '');
  ev({ ev: 'mode', ...M, hout: 3 });
  assert.equal(v.mode.hout, '');
});

test('HDR row: content -> TV, actual beats expected, warn on a difference', () => {
  const nat = (o) => ({ ok: true, mode: 'direct', hdr_src: 'hdr10', hdr_out: 'hdr10', hdr_warn: '', ...o });
  assert.deepEqual(hdrText({ ...M, hout: 'hdr10' }, nat(), t), { text: 'HDR10 → HDR10 on TV', warn: '' });
  assert.deepEqual(hdrText({ ...M, hout: '' }, nat(), t), { text: 'HDR10 → HDR10 on TV (expected)', warn: '' });
  assert.deepEqual(hdrText({ ...M, hdr: 'dv', hout: 'dv' }, nat({ hdr_src: 'dv5', hdr_out: 'dv' }), t),
    { text: 'Dolby Vision 5 → Dolby Vision on TV', warn: '' });
  const d = hdrText({ ...M, hdr: 'dv', hout: 'tonemap' }, nat({ hdr_src: 'dv8', hdr_out: 'hdr10' }), t);
  assert.equal(d.text, 'Dolby Vision 8 → tone-mapped (TV lacks this HDR)');
  assert.equal(d.warn, 'TV shows tone-mapped (TV lacks this HDR), expected HDR10 on TV.');
  // older app (no hout) / no server plan: what is known
  assert.deepEqual(hdrText({ ...M, hdr: 'hlg' }, null, t), { text: 'HLG', warn: '' });
  assert.deepEqual(hdrText({ ...M, hdr: 'sdr', hout: 'sdr' }, nat({ hdr_src: 'sdr', hdr_out: 'sdr' }), t), { text: '', warn: '' });
  assert.deepEqual(hdrText(null, null, t), { text: '', warn: '' });
  assert.deepEqual(hdrText({ ...M, hout: 'weird' }, nat({ hdr_out: 'x' }), t), { text: 'HDR10', warn: '' });
});

test('HDR row: transcode warnings', () => {
  const w = hdrText({ ...M, hdr: 'sdr', hout: 'sdr' }, { mode: 'transcode', hdr_src: 'hdr10', hdr_out: 'sdr', hdr_warn: 'washed' }, t);
  assert.equal(w.text, 'HDR10 → SDR');
  assert.match(w.warn, /without tone mapping/);
  const c = hdrText({ ...M, hdr: 'sdr', hout: 'sdr' }, { mode: 'transcode', hdr_src: 'dv5', hdr_out: 'sdr', hdr_warn: 'dvcolors' }, t);
  assert.equal(c.text, 'Dolby Vision 5 → SDR');
  assert.match(c.warn, /green \/ purple/);
});

test('infoRows: hdr row only with the native player, after Frame rate', () => {
  const rows = infoRows({ np: M, afr: 'x', hdr: 'HDR10 → HDR10 on TV' });
  const k = rows.map((r) => r[0]);
  assert.ok(k.indexOf('hdr') === k.indexOf('afr') + 1);
  // 1.1.2: the web player shows it too (hdr_tx: HDR title transcoded), see tonemap112.test.js
  assert.equal(infoRows({ hdr: 'HDR10' }).some((r) => r[0] === 'hdr'), true);
  assert.equal(infoRows({ hdr: '' }).some((r) => r[0] === 'hdr'), false);
  assert.equal(t('tools.row.hdr'), 'HDR');
});

test('Toolbox HDR row: native mode, or (1.1.2) the web player from hdr_tx', () => {
  const s = src('./Toolbox.svelte');
  // 1.1.2.1: the web note only while the web player plays transcode (webTx, see tonemap1121.test.js)
  assert.match(s, /const wt = f \? null : webTx\(vod\?\.info, vod\?\.used\?\.\(\)\);/);
  assert.match(s, /const hd = f \? hdrText\(f\.mode, vod\?\.info\?\.native, t\) : wt \? hdrText\(\{ hout: 'sdr' \}, wt, t\) : null;/);
});
