import { test } from 'node:test';
import assert from 'node:assert/strict';
import { route, oldCaches, keep, PREFIX } from './sw-rules.js';

const S = 'https://h/';
const pre = (scope) => new Set(['./', 'manifest.webmanifest', 'icons/icon-192.png'].map((f) => new URL(f, scope).href));
const get = (url, mode = 'cors', extra = {}) => ({ method: 'GET', url, mode, ...extra });

test('api never handled', () => {
  assert.equal(route(get('https://h/api/channels'), S, pre(S)), null);
  assert.equal(route(get('https://h/api/auth/status', 'navigate'), S, pre(S)), null);
  assert.equal(route(get('https://h/zapp/api/guide?hours=12'), 'https://h/zapp/', pre('https://h/zapp/')), null);
});

test('non-GET ignored', () => {
  for (const method of ['POST', 'PUT', 'DELETE', 'HEAD']) {
    assert.equal(route({ method, url: 'https://h/assets/a-1.js', mode: 'cors' }, S, pre(S)), null);
  }
});

test('cross-origin ignored', () => {
  assert.equal(route(get('https://other/assets/a-1.js'), S, pre(S)), null);
  assert.equal(route(get('https://other/', 'navigate'), S, pre(S)), null);
});

test('images and streams ignored', () => {
  assert.equal(route(get('https://h/img/abc.png', 'no-cors'), S, pre(S)), null);
  assert.equal(route(get('https://h/assets/logo-1.png'), S, pre(S)), null);
  assert.equal(route(get('https://h/live/1.ts'), S, pre(S)), null);
  assert.equal(route(get('https://h/hls/1/index.m3u8'), S, pre(S)), null);
  assert.equal(route(get('https://h/assets/a-1.js', 'cors', { range: true }), S, pre(S)), null);
});

test('precached icons and manifest cache-first', () => {
  assert.equal(route(get('https://h/icons/icon-192.png', 'no-cors'), S, pre(S)), 'cache');
  assert.equal(route(get('https://h/manifest.webmanifest'), S, pre(S)), 'cache');
});

test('navigate -> network-first', () => {
  assert.equal(route(get('https://h/', 'navigate'), S, pre(S)), 'network');
  assert.equal(route(get('https://h/?x=1', 'navigate'), S, pre(S)), 'network');
});

test('hashed assets -> cache-first', () => {
  assert.equal(route(get('https://h/assets/index-AbC12.js'), S, pre(S)), 'cache');
  assert.equal(route(get('https://h/assets/index-AbC12.css', 'no-cors'), S, pre(S)), 'cache');
});

test('old caches selected for deletion', () => {
  const cur = PREFIX + 'new';
  assert.deepEqual(oldCaches([PREFIX + 'old', cur, 'other-cache', PREFIX + 'older'], cur), [PREFIX + 'old', PREFIX + 'older']);
  assert.deepEqual(oldCaches([cur], cur), []);
});

test('base path scope works', () => {
  const Z = 'https://h/zapp/';
  assert.equal(route(get('https://h/zapp/assets/index-1.js'), Z, pre(Z)), 'cache');
  assert.equal(route(get('https://h/zapp/', 'navigate'), Z, pre(Z)), 'network');
  assert.equal(route(get('https://h/zapp/icons/icon-192.png'), Z, pre(Z)), 'cache');
  // outside the scope: not ours
  assert.equal(route(get('https://h/assets/index-1.js'), Z, pre(Z)), null);
  assert.equal(route(get('https://h/other/', 'navigate'), Z, pre(Z)), null);
});

test('only real files are kept', () => {
  assert.equal(keep(true, 'text/javascript; charset=utf-8'), true);
  assert.equal(keep(true, 'text/css'), true);
  assert.equal(keep(true, null), true);
  assert.equal(keep(false, 'text/javascript'), false); // 404 / 500
  assert.equal(keep(true, 'text/html; charset=utf-8'), false); // app page sent for a missing chunk
  assert.equal(keep(true, 'TEXT/HTML'), false);
});
