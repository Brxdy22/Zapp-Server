// node --test frontend/src/outage.test.js
import test from 'node:test';
import assert from 'node:assert/strict';

globalThis.location = { origin: 'http://zapp.local' };
const { classify, isApi, suspect } = await import('./outage-core.js');

test('classify health answers', () => {
  assert.equal(classify(null), 'server');
  assert.equal(classify({}), 'server');
  assert.equal(classify({ ok: true }), '');
  assert.equal(classify({ ok: true, upstream: 'ok' }), '');
  assert.equal(classify({ ok: true, upstream: 'down' }), 'upstream');
});

test('only same-origin api calls, never health', () => {
  assert.ok(isApi('/api/channels'));
  assert.ok(isApi('http://zapp.local/api/vod/movies?x=1'));
  assert.ok(isApi({ url: 'http://zapp.local/api/guide' }));
  assert.ok(!isApi('/api/health'));
  assert.ok(!isApi('http://zapp.local/api/health?x'));
  assert.ok(!isApi('/assets/x.js'));
  assert.ok(!isApi('https://other.example/api/x'));
  assert.ok(!isApi(undefined));
});

test('suspect statuses', () => {
  assert.deepEqual([200, 401, 404, 500, 502, 503, 504].map(suspect), [false, false, false, false, true, true, true]);
});
