// 0.6-dev86: auto-hide of the Live seek bar (idle.js) and its wiring in SeekBar.svelte / Player.svelte.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { idler, IDLE_MS, POKE_MS } from './idle.js';

const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');

// fake clock: set/clear/now driven by tick(ms)
function clock() {
  let t = 0;
  let id = 0;
  const q = new Map();
  return {
    now: () => t,
    set: (fn, ms) => (q.set(++id, { at: t + ms, fn }), id),
    clear: (k) => q.delete(k),
    tick(ms) {
      const end = t + ms;
      for (;;) {
        const due = [...q.entries()].filter(([, v]) => v.at <= end).sort((a, b) => a[1].at - b[1].at)[0];
        if (!due) break;
        q.delete(due[0]);
        t = due[1].at;
        due[1].fn();
      }
      t = end;
    },
    pending: () => q.size,
  };
}
const make = () => {
  const c = clock();
  const log = [];
  const i = idler((v) => log.push(v), c);
  return { c, log, i };
};

test('poke shows at once, hides after IDLE_MS idle', () => {
  const { c, log, i } = make();
  assert.equal(IDLE_MS, 3000);
  i.poke();
  assert.deepEqual(log, [true]);
  assert.equal(i.shown, true);
  c.tick(IDLE_MS - 1);
  assert.equal(i.shown, true);
  c.tick(1);
  assert.equal(i.shown, false);
  assert.deepEqual(log, [true, false]);
});

test('activity restarts the timer; hidden bar reappears on the next poke instantly', () => {
  const { c, log, i } = make();
  i.poke();
  c.tick(2500);
  i.poke();
  c.tick(2500);
  assert.equal(i.shown, true);
  c.tick(600);
  assert.equal(i.shown, false);
  i.poke();
  assert.equal(i.shown, true);
  assert.deepEqual(log, [true, false, true]);
});

test('mouse move storm: timer re-armed at most every POKE_MS, onShow only on change', () => {
  const { c, log, i } = make();
  let arms = 0;
  const set0 = c.set;
  c.set = (fn, ms) => (arms++, set0(fn, ms));
  const j = idler((v) => log.push(v), c);
  for (let k = 0; k < 100; k++) {
    j.poke();
    c.tick(10); // 100 events per second for 1 s
  }
  assert.ok(arms <= 1000 / POKE_MS + 1, `arms ${arms}`);
  assert.deepEqual(log, [true]);
  c.tick(IDLE_MS);
  assert.deepEqual(log, [true, false]);
  assert.equal(c.pending(), 0);
  void i;
});

test('holds keep it up past the timer; last release restarts a full idle period', () => {
  const { c, i } = make();
  i.poke();
  i.hold('hover', true);
  i.hold('paused', true);
  c.tick(10000);
  assert.equal(i.shown, true);
  i.hold('hover', false);
  c.tick(10000);
  assert.equal(i.shown, true, 'still paused');
  i.hold('paused', false);
  c.tick(IDLE_MS - 1);
  assert.equal(i.shown, true);
  c.tick(1);
  assert.equal(i.shown, false);
});

test('a hold shows a hidden bar (focus by keyboard, seeking, drag); repeated holds are no-ops', () => {
  const { c, log, i } = make();
  i.hold('focus', true);
  i.hold('focus', true);
  assert.deepEqual(log, [true]);
  i.hold('seek', true);
  i.hold('focus', false);
  c.tick(5000);
  assert.equal(i.shown, true);
  i.hold('seek', false);
  c.tick(IDLE_MS);
  assert.equal(i.shown, false);
  i.hold('nothing', false); // release of an unknown hold: nothing armed
  assert.equal(c.pending(), 0);
});

test('soon: pointer left the player hides sooner, never later, nothing while held or hidden', () => {
  const { c, i } = make();
  i.soon(1200);
  assert.equal(c.pending(), 0);
  i.poke();
  i.soon(1200);
  c.tick(1200);
  assert.equal(i.shown, false);
  i.poke();
  i.hold('drag', true);
  i.soon(500);
  c.tick(5000);
  assert.equal(i.shown, true);
});

test('dispose clears the timer and holds', () => {
  const { c, log, i } = make();
  i.poke();
  i.hold('hover', true);
  i.dispose();
  assert.equal(c.pending(), 0);
  c.tick(10000);
  assert.deepEqual(log, [true]);
});

test('SeekBar wiring: one idler per bar, passive listeners on the tile, all removed, cursor via .idle', () => {
  const sb = src('./SeekBar.svelte');
  assert.match(sb, /import \{ idler \} from '\.\/idle\.js'/);
  assert.equal((sb.match(/idler\(/g) || []).length, 1);
  for (const ev of ['pointermove', 'pointerdown', 'pointerover', 'pointerleave', 'focusin', 'focusout']) {
    assert.match(sb, new RegExp(`tile\\.addEventListener\\('${ev}'`));
    assert.match(sb, new RegExp(`tile\\.removeEventListener\\('${ev}'`));
  }
  assert.match(sb, /tile\.addEventListener\('pointermove', move, o\)/);
  assert.match(sb, /const o = \{ passive: true \}/);
  assert.match(sb, /removeEventListener\('keydown', key, o\)/);
  assert.match(sb, /i\.dispose\(\)/);
  assert.match(sb, /tile\.classList\.toggle\('idle', !v\)/);
  assert.match(sb, /tile\.classList\.remove\('idle'\)/);
  assert.match(sb, /hold\('paused', p\)/);
  assert.match(sb, /hold\('drag', true\)/);
  assert.match(sb, /hold\('drag', false\)/);
  assert.match(sb, /:focus-visible/); // keyboard focus on a control holds, a mouse click does not
  // hidden = transparent, never display:none (focus can land in it)
  assert.match(sb, /\.seek \{[^}]*opacity: 0;[^}]*pointer-events: none;/s);
  assert.doesNotMatch(sb, /\.seek[^{]*\{[^}]*display: none/);
  const pl = src('./Player.svelte');
  assert.match(pl, /\.screen:global\(\.idle\),\s*\.screen:global\(\.idle\) video \{\s*cursor: none;/);
});
