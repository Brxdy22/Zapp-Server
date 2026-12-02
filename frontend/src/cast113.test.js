import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');

// dev113 (F5): Cast / AirPlay on the web
test('web live tiles allow remote playback; the TV keeps it off', () => {
  const p = src('./Player.svelte');
  assert.doesNotMatch(p, /controlslist="[^"]*noremoteplayback/); // no fixed noremoteplayback any more
  assert.match(p, /controlslist=\{TV \? 'nodownload noplaybackrate noremoteplayback' : 'nodownload noplaybackrate'\}/);
  assert.match(p, /disableremoteplayback=\{TV \|\| undefined\}/);
  assert.match(p, /<video bind:this=\{videos\[i\]\}.* use:castWatch /);
});

test('no player turns remote playback off on the web', () => {
  for (const f of ['./Player.svelte', './VodPlayer.svelte', './player.svelte.js', './Trailer.svelte']) {
    const s = src(f).replace(/controlslist=\{TV \?[^}]*\}/, '').replace(/disableremoteplayback=\{TV \|\| undefined\}/, '');
    assert.doesNotMatch(s, /noremoteplayback|disableRemotePlayback\s*=\s*true|disableremoteplayback(?!=\{TV)/i, f);
  }
});

test('cast button shows only with a device, on live (floating + docked) and VOD', () => {
  const p = src('./Player.svelte');
  assert.equal((p.match(/\{#if CAST\.ok\}<button.*?castPick\(activeVideo\(\)\)/g) || []).length, 2);
  const v = src('./VodPlayer.svelte');
  assert.match(v, /use:castWatch/);
  assert.match(v, /\{#if CAST\.ok\}<button class:on=\{CAST\.on\} onclick=\{\(\) => castPick\(video\)\}/);
  assert.match(src('./locales/en.json'), /"cast": "Cast \/ AirPlay to a TV"/);
});

test('cast module: never on TV, no polling, availability from the browser', () => {
  const c = src('./cast.svelte.js');
  assert.match(c, /if \(TV \|\| typeof window === 'undefined'\) return '';/);
  assert.match(c, /webkitplaybacktargetavailabilitychanged/);
  assert.match(c, /watchAvailability/);
  assert.match(c, /cancelWatchAvailability/); // cleaned up on unmount
  assert.doesNotMatch(c, /setInterval|setTimeout|fetch\(/);
});

test('Safari hls.js (ManagedMediaSource) gets the HLS URL as AirPlay alternative', () => {
  const c = src('./cast.svelte.js');
  assert.match(c, /castKind !== 'air' \|\| !v \|\| !v\.disableRemotePlayback \|\| typeof self\.ManagedMediaSource === 'undefined'/);
  assert.match(c, /s\.type = 'application\/x-mpegURL'/);
  assert.match(c, /v\.disableRemotePlayback = false/);
  // hooked on MEDIA_ATTACHING (after hls.js's own handler, again after recoverMediaError), only when AirPlay exists
  for (const f of ['./player.svelte.js', './VodPlayer.svelte']) {
    const s = src(f);
    const at = s.indexOf("if (castKind === 'air') h.on(Hls.Events.MEDIA_ATTACHING, () => castAlt(video, src))");
    assert.ok(at > 0, f);
    assert.ok(at < s.indexOf('h.attachMedia(video)', at), f);
  }
});
