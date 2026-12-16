import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { hdrText, infoRows } from './toolbox.js';

// 1.1.2: server GPU tone-map (hdr_warn tonemapped) and the web player's HDR note (info.hdr_tx)
const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');
const EN = JSON.parse(src('./locales/en.json'));
const get = (k) => k.split('.').reduce((o, x) => o?.[x], EN);
const t = (k, p = {}) => String(get(k) ?? k).replace(/\{(\w+)\}/g, (_, x) => p[x] ?? '');
const WEB = { hout: 'sdr' };
const tx = (o) => ({ hdr_src: 'hdr10', hdr_out: 'sdr', hdr_warn: 'tonemapped', ...o });

test('tonemapped: note in the text, no warning', () => {
  assert.deepEqual(hdrText(WEB, tx(), t), { text: 'HDR10 → SDR · tone-mapped to SDR on the server GPU', warn: '' });
  assert.equal(hdrText(WEB, tx({ hdr_src: 'hlg' }), t).text, 'HLG → SDR · tone-mapped to SDR on the server GPU');
  assert.equal(hdrText(WEB, tx({ hdr_src: 'dv8' }), t).text, 'Dolby Vision 8 → SDR · tone-mapped to SDR on the server GPU');
  // native player on a transcode: same note
  const np = { fps: 24, hdr: 'sdr', hout: 'sdr' };
  assert.deepEqual(hdrText(np, { mode: 'transcode', ...tx() }, t).warn, '');
});

test('web: pale fallback and DV5 still warn', () => {
  const w = hdrText(WEB, tx({ hdr_warn: 'washed' }), t);
  assert.equal(w.text, 'HDR10 → SDR');
  assert.match(w.warn, /without tone mapping/);
  const d = hdrText(WEB, tx({ hdr_src: 'dv5', hdr_warn: 'dvcolors' }), t);
  assert.equal(d.text, 'Dolby Vision 5 → SDR');
  assert.match(d.warn, /green \/ purple/);
});

test('web: HDR row shown without the native player', () => {
  const rows = infoRows({ hdr: 'HDR10 → SDR', vod: { video: { codec: 'hevc' } } });
  assert.deepEqual(rows.find((r) => r[0] === 'hdr'), ['hdr', 'HDR10 → SDR']);
  assert.equal(infoRows({ vod: { video: { codec: 'h264' } } }).some((r) => r[0] === 'hdr'), false);
});

test('en.json has the new key', () => {
  assert.equal(typeof EN.tools.hdr.tm, 'string');
});
