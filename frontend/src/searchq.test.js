import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { normQ, hiddenBy, searchAll, MAX_Q } from './searchq.js';

const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');

test('normQ: one cleanup for every search field (backend search.clean_q)', () => {
  assert.equal(normQ("  Checkin'   It\tTwice \n"), "Checkin' It Twice");
  assert.equal(normQ('Checkin’ It Twice'), 'Checkin’ It Twice'); // apostrophes stay: the server folds them
  assert.equal(normQ(''), '');
  assert.equal(normQ(null), '');
  assert.equal(normQ(undefined), '');
  assert.equal(normQ('x'.repeat(300)).length, MAX_Q);
});

test('normQ: dev80.1 apostrophe spellings reach the server as typed (it folds Dont = Don\'t = Don’t)', () => {
  for (const q of ["Don't Stop", 'Don’t Stop', 'Donʼt Stop', 'Dont Stop', "O'Brien", "Rock 'n' Roll"]) {
    assert.equal(normQ(`  ${q} `), q);
  }
  assert.equal(normQ("don't   stop"), "don't stop");
});

test('hiddenBy: matches the grid filters hide', () => {
  assert.equal(hiddenBy({ count: 0, all: 1 }), 1);
  assert.equal(hiddenBy({ count: 2, all: 5 }), 3);
  assert.equal(hiddenBy({ count: 2 }), 0);
  assert.equal(hiddenBy({ count: 3, all: 3 }), 0);
  assert.equal(hiddenBy(null), 0);
});

test('searchAll: every filter off, query and sort kept', () => {
  const f = { q: "Checkin' It Twice", sort: 'relevance', c: 'Holiday', r: '7', ws: 'unwatched', yf: '2000', yt: '2010', g: ['Drama'], gm: 'any', coll: true };
  const g = f.g;
  searchAll(f);
  assert.deepEqual(f, { q: "Checkin' It Twice", sort: 'relevance', c: '', r: '', ws: '', yf: '', yt: '', g: [], gm: 'all', coll: false });
  assert.notEqual(f.g, g); // a new array: the grid's $state sees the change
});

test('Movies / Series grid and the Dashboard box share the cleanup; grid input is not autocorrected', () => {
  const mv = src('./Movies.svelte');
  const cs = src('./CatSearch.svelte');
  assert.match(cs, /import \{ normQ \} from '\.\/searchq\.js'/);
  assert.match(cs, /const text = normQ\(q\)/);
  assert.match(mv, /from '\.\/searchq\.js'/);
  assert.doesNotMatch(mv, /f\.q\.trim\(\)/); // every query use goes through normQ
  assert.match(src('./vodfilter.js'), /p\.set\('q', normQ\(f\.q\)\)/); // dev111: builders in vodfilter.js
  const input = mv.match(/<input type="search"[^>]*>/s)[0];
  assert.match(input, /spellcheck="false"/);
  assert.match(input, /autocomplete="off"/);
  assert.match(mv, /hid = hiddenBy\(d\)/); // the hint follows every answer
  assert.match(mv, /searchAll\(f\)/);
});

test('locale has the hint strings', () => {
  const en = JSON.parse(src('./locales/en.json'));
  assert.ok(en.vodfilter.hidden.one.includes('{count}'));
  assert.ok(en.vodfilter.hidden.other.includes('{count}'));
  assert.ok(en.vodfilter.searchAll.includes('{noun}'));
});
