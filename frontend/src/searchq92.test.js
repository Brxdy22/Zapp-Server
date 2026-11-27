import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { foldName } from './searchq.js';

// dev92: Guide channel search folds apostrophes like the backend (search.fold): "Dont" finds "Don't"
test('foldName drops apostrophes in every spelling, keeps accents rule', () => {
  for (const s of ["Don't", 'Don’t', 'Don‘t', 'Donʼt', 'Don´t', 'Don`t', 'Don＇t', 'Dont', "DON'T"])
    assert.equal(foldName(s), 'dont', s);
  assert.equal(foldName("Nick's Kids"), 'nicks kids');
  assert.equal(foldName('Café Télé'), 'cafe tele');
  assert.equal(foldName('Москва'), 'москва');
  assert.equal(foldName(''), '');
  assert.equal(foldName(null), '');
  assert.ok(foldName("O'Brien TV").includes(foldName('obrien')));
  assert.ok(foldName("Don't Stop").includes(foldName("Don't")));
});

test('Guide uses the shared fold', () => {
  const src = readFileSync(new URL('./Guide.svelte', import.meta.url), 'utf8');
  assert.match(src, /const fold = foldName;/);
});
