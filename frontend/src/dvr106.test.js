// node --test frontend/src/dvr106.test.js : dev106 P2 (kid mark refused while recording / finished: own toast,
// optimistic edit rolled back)
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const read = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');

test('kid mark refusal: toast per reason, rollback', () => {
  const s = read('./dvr.svelte.js');
  assert.match(s, /KID_NO = \{ recording: 'dvr\.toast\.kidRecording', finished: 'dvr\.toast\.kidFinished' \}/);
  assert.match(s, /r\.status === 409 && KID_NO\[r\.d\?\.reason\]/);
  assert.match(s, /return flash\(no\), refresh\(\), 'refused'/);
  const en = JSON.parse(read('./locales/en.json'));
  assert.ok(en.dvr.toast.kidRecording && en.dvr.toast.kidFinished);
  assert.match(read('./Recordings.svelte'), /res === 'err' \|\| res === 'refused'/);
});
