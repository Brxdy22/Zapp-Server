import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { shows } from './access.js';

const src = (p) => readFileSync(new URL(p, import.meta.url), 'utf8');

test('account health: admin web only, lazy chunk, one memory read, no URLs shown', () => {
  assert.equal(shows({ enabled: true, admin: false }, 'health'), false);
  assert.match(src('./Settings.svelte'), /\{#if shows\(who, 'health'\) && !TV\}\{#await lazy\(import\('\.\/AccountHealth\.svelte'\), 'health'\)/);
  const c = src('./AccountHealth.svelte');
  assert.equal((c.match(/fetch\(/g) || []).length, 1);
  assert.doesNotMatch(c, /setInterval|server_url/);
  const en = JSON.parse(src('./locales/en.json'));
  assert.deepEqual(Object.keys(en.health.state), ['ok', 'slow', 'refused', 'unknown']);
});
