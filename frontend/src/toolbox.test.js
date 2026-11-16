// node --test frontend/src/toolbox.test.js
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { ahead, rate, infoRows } from './toolbox.js';
import { aspectStyle, aspectPut } from './aspect.js';
import { clampDelay } from './subfeed.js';

const tr = (...r) => ({ length: r.length, start: (i) => r[i][0], end: (i) => r[i][1] });

test('buffer ahead of the play spot', () => {
  assert.equal(ahead(tr([0, 10], [20, 30]), 5), 5);
  assert.equal(ahead(tr([0, 10], [20, 30]), 15), 0);
  assert.equal(ahead(tr([20, 30]), 19.75), 10.25);
  assert.equal(ahead(null, 3), 0);
});

test('rates', () => {
  assert.equal(rate(4200000), '4.2 Mb/s');
  assert.equal(rate(640, true), '640 kb/s');
  assert.equal(rate(0), '');
  assert.equal(rate(undefined), '');
});

test('info rows: live server stats, element wins for resolution, no url field', () => {
  const rows = infoRows({
    el: { w: 1920, h: 1080, dropped: 2, total: 900, buf: 8.04 },
    live: { m3u_profile_name: 'Main', stream_name: 'News HD', video_codec: 'h264', source_fps: 29.97,
      resolution: '1280x720', audio_codec: 'ac3', audio_out: 'aac', source_bitrate: 5200 },
  });
  const m = Object.fromEntries(rows);
  assert.equal(m.src, 'Main');
  assert.equal(m.video, 'H264 · 30 fps');
  assert.equal(m.res, '1920×1080');
  assert.equal(m.audio, 'AC3 → AAC');
  assert.equal(m.bitrate, '5.2 Mb/s');
  assert.equal(m.buffer, '8.0 s');
  assert.equal(m.dropped, '2 / 900');
});

test('info rows: vod probe, nothing known gives nothing', () => {
  const m = Object.fromEntries(infoRows({ vod: { video: { codec: 'hevc', width: 3840, height: 2160 }, audio: { codec: 'eac3', channels: 6 }, bitrate: 9e6 }, src: 'B' }));
  assert.deepEqual(m, { src: 'B', video: 'HEVC', res: '3840×2160', audio: 'EAC3 6ch', bitrate: '9.0 Mb/s' });
  assert.deepEqual(infoRows({}), []);
});

test('aspect styles and the capped per-channel map', () => {
  assert.deepEqual(aspectStyle('fit'), ['', '']);
  assert.deepEqual(aspectStyle('fill'), ['cover', '']);
  assert.deepEqual(aspectStyle('stretch'), ['fill', '']);
  assert.equal(aspectStyle('zoom')[0], 'contain');
  assert.match(aspectStyle('zoom')[1], /^scale\(/);
  assert.deepEqual(aspectStyle('bogus'), ['', '']);
  let m = aspectPut({}, 'ch:1', 'zoom');
  assert.deepEqual(m, { 'ch:1': 'zoom' });
  m = aspectPut(m, 'ch:1', 'fit');
  assert.deepEqual(m, {}); // fit is the default: not stored
  m = aspectPut(aspectPut(aspectPut({}, 'a', 'fill'), 'b', 'fill', 2), 'c', 'fill', 2);
  assert.deepEqual(Object.keys(m), ['b', 'c']); // oldest dropped
  assert.deepEqual(aspectPut({ 'ch:2': 'fill' }, 'ch:2', 'zoom', 5), { 'ch:2': 'zoom' });
  assert.deepEqual(aspectPut({}, 'x', 'weird'), {});
});

test('subtitle delay clamp', () => {
  assert.equal(clampDelay(0.26), 0.25);
  assert.equal(clampDelay(-30), -10);
  assert.equal(clampDelay('x'), 0);
});
