// node --test frontend/src/kidtv.test.js
// dev52 TV fixes (source-level, Svelte files are not importable here): PIN pad keys (capture, repeat, keyup,
// the OK guard), OK never `disabled`, focus back to the opener, TV read-only kid settings, profile menu arrows.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { enterKey, menuKey } from './psnav.js';

const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');
const pad = src('./PinPad.svelte');

test('pad: window capture keydown only, keys used up, repeat and early OK eaten, no keyup listener', () => {
  assert.match(pad, /addEventListener\('keydown', key, true\)/);
  assert.match(pad, /removeEventListener\('keydown', key, true\)/);
  assert.doesNotMatch(pad, /keyup/);
  assert.match(pad, /e\.preventDefault\(\);\s*e\.stopImmediatePropagation\(\);/);
  assert.match(pad, /if \(e\.repeat \|\| \(isOk\(e\.key\) && fresh\(\)\)\) \{/);
  assert.match(pad, /onclick=\{\(\) => !fresh\(\) && press\('Enter'\)\}/); // an OK click right after open: ignored
  assert.match(pad, /const c = entry\(seq, first, confirm\);/); // compare: pin-core entry() (tested)
});

test('pad: OK is aria-disabled, never disabled (a disabled focused button lost focus -> tvnav moved it up)', () => {
  const ok = pad.match(/<button type="button" class="ok"[^>]*>/s)[0];
  assert.doesNotMatch(ok, /\sdisabled=/);
  assert.match(ok, /aria-disabled=\{busy \|\| !!waitS\}/);
  assert.match(pad, /if \(busy \|\| waitS\) return;/); // send() still refuses while busy / waiting
});

test('pad: focus goes back to the opener (or its [data-pin-home] box), SetGate opts out', () => {
  assert.match(pad, /const opener = typeof document !== 'undefined' \? document\.activeElement : null;/);
  // opener read before onMount moves the focus to OK
  assert.ok(pad.indexOf('const opener') < pad.indexOf('onMount('));
  assert.match(pad, /onDestroy\(\(\) => \{[^}]*restore\(\);/s);
  assert.match(src('./KidSettings.svelte'), /<div class="act" data-pin-home>/);
  assert.match(src('./SetGate.svelte'), /refocus=\{false\}/);
  // the leave-kid pad: the focus is put on the avatar before the menu item goes away
  const sw = src('./ProfileSwitch.svelte');
  assert.ok(sw.indexOf("querySelector('.me')?.focus({ preventScroll: true })") < sw.indexOf('open = false;\n    const [M, I]'));
});

test('kid settings: read only on the TV app (server refuses devices), with the reason', () => {
  const k = src('./KidSettings.svelte');
  assert.match(k, /const ro = \$derived\(P\.device\);/);
  assert.match(k, /\{#if ro\}\s*<span class="st">/);
  assert.match(k, /d\.code === 'device' \? t\('kid\.tvOnly'\)/);
  assert.equal((k.match(/disabled=\{ro \|\| busy/g) || []).length, 4);
  assert.match(pad, /a\?\.code === 'device' \? t\('kid\.tvOnly'\)/);
  assert.ok(JSON.parse(src('./locales/en.json')).kid.tvOnly);
});

const R = (left, top, w, h) => ({ left, top, right: left + w, bottom: top + h });

test('profile menu: the arrow toward the menu enters it (rail: Right; phone bar: Up)', () => {
  const me = R(0, 600, 80, 50);
  assert.equal(enterKey(me, R(86, 480, 180, 170)), 'ArrowRight'); // side rail: menu to the right
  assert.equal(enterKey(R(300, 800, 60, 40), R(200, 640, 180, 150)), 'ArrowUp'); // phone: above
  assert.equal(enterKey(me, R(0, 660, 180, 100)), 'ArrowDown');
  // rail: Right from the avatar -> first item; Down/Up walk (no wrap); Left closes back to the avatar
  assert.deepEqual(menuKey('ArrowRight', -1, 3, 'ArrowRight'), { to: 0, used: true });
  assert.deepEqual(menuKey('ArrowDown', -1, 3, 'ArrowRight'), { to: null, used: false }); // tvnav's
  assert.deepEqual(menuKey('ArrowDown', 0, 3, 'ArrowRight'), { to: 1, used: true });
  assert.deepEqual(menuKey('ArrowDown', 2, 3, 'ArrowRight'), { to: null, used: true });
  assert.deepEqual(menuKey('ArrowUp', 0, 3, 'ArrowRight'), { to: null, used: true });
  assert.deepEqual(menuKey('ArrowLeft', 1, 3, 'ArrowRight'), { to: -1, used: true });
  assert.deepEqual(menuKey('ArrowRight', 1, 3, 'ArrowRight'), { to: null, used: true }); // never jumps to the page
  // phone: Up enters at the item nearest the avatar (last), Down from the last goes back
  assert.deepEqual(menuKey('ArrowUp', -1, 3, 'ArrowUp'), { to: 2, used: true });
  assert.deepEqual(menuKey('ArrowDown', 2, 3, 'ArrowUp'), { to: -1, used: true });
  assert.deepEqual(menuKey('ArrowDown', 0, 3, 'ArrowUp'), { to: 1, used: true });
  assert.deepEqual(menuKey('Enter', 0, 3, 'ArrowRight'), { to: null, used: false });
});

test('profile menu: wired in ProfileSwitch, used keys prevented, keyboard open focuses the first item', () => {
  const sw = src('./ProfileSwitch.svelte');
  assert.match(sw, /<div class="ps" bind:this=\{root\} onkeydown=\{navKey\}>/);
  assert.match(sw, /if \(!r\.used\) return;\s*e\.preventDefault\(\);/);
  assert.match(sw, /onclick=\{toggle\}/);
  assert.match(sw, /if \(!open \|\| e\.detail !== 0\) return;/);
  assert.match(sw, /\.menu \{[^}]*flex-direction: column;/s); // the list is vertical: Up / Down walk it
});
