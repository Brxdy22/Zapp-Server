// node --test frontend/src/login-core.test.js
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { agentLabel, errKey, waitOf } from './login-core.js';
import { flat } from './i18n-core.js';

test('error keys', () => {
  assert.equal(errKey(401, 'bad_credentials'), 'login.wrong');
  assert.equal(errKey(403, 'forbidden'), 'login.forbidden');
  assert.equal(errKey(503, 'unreachable'), 'login.upstream');
  assert.equal(errKey(502), 'login.upstream'); // proxy error page, no JSON
  assert.equal(errKey(403), 'login.forbidden');
  assert.equal(errKey(400, 'bad_body'), 'login.wrong');
  const en = flat(JSON.parse(readFileSync(new URL('./locales/en.json', import.meta.url))));
  for (const k of ['login.wrong', 'login.forbidden', 'login.upstream', 'login.tooMany', 'login.unknownAgent'])
    assert.ok(en.has(k), k);
});

test('wait after 429', () => {
  assert.equal(waitOf({ wait: 31 }, '10'), 31);
  assert.equal(waitOf({}, '42'), 42);
  assert.equal(waitOf(null, null), 5);
  assert.equal(waitOf({ wait: 0.2 }), 1);
  assert.equal(waitOf({ wait: 'x' }, 'y'), 5);
});

test('user agent label', () => {
  const ff = 'Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0';
  const ch = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0 Safari/537.36';
  const sa = 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1';
  const ed = ch + ' Edg/140.0';
  assert.equal(agentLabel(ff), 'Firefox · Linux');
  assert.equal(agentLabel(ch), 'Chrome · Windows');
  assert.equal(agentLabel(sa), 'Safari · iOS');
  assert.equal(agentLabel(ed), 'Edge · Windows');
  assert.equal(agentLabel('curl/8.5'), 'curl');
  assert.equal(agentLabel(''), '');
  assert.equal(agentLabel(null), '');
});
