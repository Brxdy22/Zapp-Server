// dev114 (F6): online subtitles: language pick, VodTracks list + direct play, menu entry, lazy chunk wiring.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { firstLang } from './osubs.js';

const src = (f) => readFileSync(new URL(`./${f}`, import.meta.url), 'utf8');

test('firstLang order and normalising', () => {
  assert.equal(firstLang('', 'de'), 'de');
  assert.equal(firstLang('on', 'fr-CA'), 'fr');
  assert.equal(firstLang('ger', 'en'), 'de');
  assert.equal(firstLang('es', 'en', 'it'), 'it');
  assert.equal(firstLang('', '', 'pt-BR'), 'pt-br');
  assert.equal(firstLang('', 'x1', 'bogus1'), 'en');
  assert.equal(firstLang(null, undefined), 'en');
});

test('VodTracks: online subs after own, direct play kept, pick saved on the server', () => {
  const s = src('vodtracks.svelte.js');
  assert.match(s, /this\.subs = \[\.\.\.own, \.\.\.\(os\?\.list \|\| \[\]\)\.map\(online\)\]/);
  assert.match(s, /this\.sub >= 0 && !this\.subs\[this\.sub\]\?\.online/); // mode(): online sub does not force remux
  assert.match(s, /subsFile\(video, `\$\{this\.base\}\/osubs\/\$\{s\.online\}\.vtt`\)/);
  assert.match(s, /osubs\/pick`/);
  assert.match(s, /startSub\(own,/); // prefs pick among the title's own tracks only
});

test('menu entry + lazy dialog, nothing in the main bundle', () => {
  const m = src('TrackMenu.svelte');
  assert.match(m, /data\.search && ctl\.openSearch/);
  const p = src('VodPlayer.svelte');
  assert.match(p, /lazy\(import\('\.\/SubSearch\.svelte'\), 'osubs'\)/);
  assert.match(p, /\.osdlg/); // controls stay up while the dialog is open
  assert.doesNotMatch(src('main.js'), /SubSearch|osubs/);
  const d = src('SubSearch.svelte');
  assert.match(d, /aria-modal="true"/);
  assert.match(d, /k === 'Escape' \|\| k === 'GoBack' \|\| k === 'BrowserBack'/);
  const set = src('Settings.svelte');
  assert.match(set, /shows\(who, 'osubs'\)\}\{#if !TV\}\{#await lazy\(import\('\.\/OSubsKey\.svelte'\), 'osubs'\)/);
  const k = src('OSubsKey.svelte');
  assert.match(k, /type="password"/);
  assert.match(k, /autocomplete="off"/);
});

test('en strings', () => {
  const en = JSON.parse(src('locales/en.json'));
  for (const k of ['title', 'lang', 'searching', 'none', 'search', 'online', 'hi', 'note']) assert.ok(en.osubs[k], k);
  for (const k of ['off', 'key', 'kid', 'down', 'pack', 'big', 'bad', 'empty']) assert.ok(en.osubs.err[k], k);
  for (const k of ['title', 'hint', 'placeholder', 'save', 'clear', 'isSet', 'notSet', 'saved', 'bad']) assert.ok(en.osubs.set[k], k);
});
