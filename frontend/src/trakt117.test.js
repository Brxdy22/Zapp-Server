// dev117: Trakt client secret optional (public / PKCE app). Save needs the id only; an entered secret is still checked.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const src = (p) => readFileSync(new URL(p, import.meta.url), 'utf8');

test('admin form: save with id only, secret optional', () => {
  const ts = src('./TraktSettings.svelte');
  assert.match(ts, /disabled=\{busy \|\| !cid\.trim\(\)\}/);
  assert.doesNotMatch(ts, /!sec\.trim\(\)/);
  assert.match(ts, /OK\.test\(body\.id\) && \(!body\.secret \|\| OK\.test\(body\.secret\)\)/);
  assert.doesNotMatch(ts, /secret\s*=\s*j\./); // still never reads a secret back
  const en = JSON.parse(src('./locales/en.json'));
  assert.match(en.trakt.app.secret, /optional/i);
  assert.match(en.trakt.app.hint, /optional/i);
});
