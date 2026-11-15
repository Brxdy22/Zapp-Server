// node --test frontend/src/playerring.test.js
// Multiview active ring: the player box clips with overflow:hidden + rounded corners, so a square ring
// lost its corners wherever a tile touched them (left tile's top-left / bottom-left). The ring must carry
// the same radius as the player box so every corner shows, and stay an overlay (no layout shift).
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const css = readFileSync(new URL('./Player.svelte', import.meta.url), 'utf8').split('<style>')[1];
const rule = (sel) => {
  const m = css.match(new RegExp(sel.replace(/[.:()]/g, '\\$&') + '\\s*\\{([^}]*)\\}'));
  assert.ok(m, `rule ${sel} missing`);
  return m[1];
};

test('active ring is rounded like the clipping player box', () => {
  const player = rule('.player');
  assert.match(player, /overflow:\s*hidden/);
  const radius = player.match(/border-radius:\s*([^;]+);/)[1].trim();
  const ring = rule('.screen.active::after');
  assert.equal(ring.match(/border-radius:\s*([^;]+);/)?.[1].trim(), radius);
});

test('active ring is an overlay: absolute, inset 0, no pointer events', () => {
  const ring = rule('.screen.active::after');
  assert.match(ring, /position:\s*absolute/);
  assert.match(ring, /inset:\s*0/);
  assert.match(ring, /pointer-events:\s*none/);
  assert.doesNotMatch(ring, /margin|outline-offset/);
});
