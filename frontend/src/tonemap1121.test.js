import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { hdrText, webTx } from './toolbox.js';

// 1.1.2.1: the web player's HDR note follows the mode it really plays (hand pick / fallback to transcode too)
const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');
const EN = JSON.parse(src('./locales/en.json'));
const get = (k) => k.split('.').reduce((o, x) => o?.[x], EN);
const t = (k, p = {}) => String(get(k) ?? k).replace(/\{(\w+)\}/g, (_, x) => p[x] ?? '');
const TX = { hdr_src: 'hdr10', hdr_out: 'sdr', hdr_warn: 'tonemapped' };

test('webTx: note only while the web player plays transcode', () => {
  const info = { auto: 'remux', hdr_tx: TX }; // HDR title whose auto is remux
  assert.equal(webTx(info, 'remux'), null);
  assert.equal(webTx(info, 'direct'), null);
  assert.equal(webTx(info, ''), null); // starting / switching: nothing yet
  assert.equal(webTx(info, 'transcode'), TX); // switched by hand or by fallback
  assert.equal(webTx({ auto: 'transcode', hdr_tx: TX }, 'transcode'), TX); // 1.1.2 case kept
  assert.equal(webTx({ auto: 'transcode' }, 'transcode'), null); // SDR: no hdr_tx
  assert.equal(webTx(null, 'transcode'), null);
  assert.equal(webTx(undefined, undefined), null);
});

test('switched to transcode: tone-map note shows', () => {
  const tx = webTx({ auto: 'direct', hdr_tx: TX }, 'transcode');
  assert.deepEqual(hdrText({ hout: 'sdr' }, tx, t), { text: 'HDR10 → SDR · tone-mapped to SDR on the server GPU', warn: '' });
});

test('VodPlayer hands the playing mode to the Toolbox', () => {
  assert.match(src('./VodPlayer.svelte'), /vod=\{\{ info, base, used: \(\) => used, /);
  assert.match(src('./Toolbox.svelte'), /import \{[^}]*\bwebTx\b[^}]*\} from '\.\/toolbox\.js';/);
});
