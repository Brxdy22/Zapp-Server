// node --test frontend/src/dvr105.test.js : dev105 P1 fixes (ask answer order, bounded seen set, rules header cut,
// Recordings rollback)
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { answerSteps, seenAdd } from './dvrcore.js';

const read = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');

test('allow POST failure keeps stream', async () => {
  const order = [];
  const close = () => order.push('close');
  for (const [r, want] of [
    [{ ok: false, status: 404 }, 'gone'],
    [{ ok: false, status: 0 }, 'err'],
    [{ ok: false, status: 502 }, 'err'],
    [null, 'err'],
  ]) {
    order.length = 0;
    assert.equal(await answerSteps('allow', async () => (order.push('post'), r), close), want);
    assert.deepEqual(order, ['post']); // never closed
  }
  order.length = 0;
  assert.equal(await answerSteps('allow', async () => (order.push('post'), { ok: true, status: 200 }), close), 'ok');
  assert.deepEqual(order, ['post', 'close']); // POST first, then close
  order.length = 0;
  assert.equal(await answerSteps('skip', async () => ({ ok: true }), close), 'ok');
  assert.deepEqual(order, []); // skip never closes
  const dv = read('./dvr.svelte.js');
  const fn = dv.slice(dv.indexOf('export async function answerAsk'), dv.indexOf('export const closeDlg'));
  assert.match(fn, /answerSteps\(/);
  assert.match(fn, /askGone/);
  assert.ok(fn.indexOf('call(') < fn.indexOf('exit()'));
  const en = JSON.parse(read('./locales/en.json'));
  assert.ok(en.dvr.toast.askGone && en.dvr.toast.askFailed);
});

test('memory prune: seen set bounded', () => {
  const s = new Set();
  for (let i = 0; i < 500; i++) seenAdd(s, `r${i}`);
  assert.equal(s.size, 50);
  assert.ok(s.has('r499') && !s.has('r0'));
  assert.match(read('./dvr.svelte.js'), /seenAdd\(seen,/);
});

test('rules header cut: whole list read once per tag', () => {
  const dv = read('./dvr.svelte.js');
  assert.match(dv, /x-zapp-dvr-rules-more/);
  assert.match(dv, /fetch\('\/api\/dvr\/rules'\)/);
});

test('Recordings rollback: no stale list after a refresh landed', () => {
  const r = read('./Recordings.svelte');
  assert.match(r, /if \(\(res === 'err' \|\| res === 'refused'\) && at === landed\) items = before;/);
  assert.match(r, /landed\+\+;/);
});
