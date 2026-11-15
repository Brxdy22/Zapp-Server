// node --test frontend/src/catrows.test.js
import test from 'node:test';
import assert from 'node:assert/strict';
import { epCode, fracOf, contProg, shortDur, liveProg, topByKind, genreHue, genreHref, wallPosters, boxLink } from './catrows.js';

test('episode code from the resume label', () => {
  assert.deepEqual(epCode('S3E18 · The Title'), { s: 3, e: 18 });
  assert.deepEqual(epCode('S1E2'), { s: 1, e: 2 });
  assert.equal(epCode('Title S1E2'), null);
  assert.equal(epCode(''), null);
  assert.equal(epCode(undefined), null);
});

test('progress share and short durations', () => {
  assert.equal(fracOf(30, 60), 0.5);
  assert.equal(fracOf(90, 60), 1);
  assert.equal(fracOf(10, 0), 0);
  assert.equal(shortDur(3720), '1h 2m');
  assert.equal(shortDur(7200), '2h');
  assert.equal(shortDur(600), '10m');
  assert.equal(shortDur(20), '<1m');
  assert.equal(shortDur(-5), '<1m');
});

test('live programme progress', () => {
  const p = { start: '2026-01-01T10:00:00Z', end: '2026-01-01T11:00:00Z', title: 'x' };
  const a = Date.parse(p.start) / 1000;
  assert.deepEqual(liveProg(p, a + 900), { f: 0.25, left: 2700 });
  assert.equal(liveProg(p, a - 1), null);
  assert.equal(liveProg(p, a + 3600), null);
  assert.equal(liveProg(null, a), null);
  assert.equal(liveProg({ start: 'bad', end: 'bad' }, a), null);
});

test('top 10 per kind keeps order', () => {
  const l = [{ kind: 'movie', id: 1 }, { kind: 'series', id: 2 }, { kind: 'movie', id: 3 }];
  assert.deepEqual(topByKind(l, 'movie').map((c) => c.id), [1, 3]);
  assert.deepEqual(topByKind(l, 'series', 1).map((c) => c.id), [2]);
  assert.deepEqual(topByKind(null, 'movie'), []);
});

test('genre hues and links', () => {
  assert.equal(genreHue('Horror'), 355);
  const h = genreHue('Something New');
  assert.ok(h >= 0 && h < 360);
  assert.equal(genreHue('Something New'), h); // stable
  assert.equal(genreHref('Science Fiction'), '#/movies?g=Science%20Fiction');
  assert.equal(genreHref('Kids'), '#/series?g=Kids');
  assert.equal(genreHref('Kids', 'movie'), '#/movies?g=Kids');
  assert.equal(genreHref('Drama', 'series'), '#/series?g=Drama');
});

test('poster wall: distinct, cycled, needs a minimum', () => {
  const a = [{ poster: 'p1' }, { poster: 'p2' }, { poster: null }, { poster: 'p1' }];
  const b = [{ poster: 'p3' }];
  assert.deepEqual(wallPosters([a, b], 5, 3), ['p1', 'p2', 'p3', 'p1', 'p2']);
  assert.deepEqual(wallPosters([a], 5, 3), []);
  assert.deepEqual(wallPosters([a, b], 2, 2), ['p1', 'p2']);
});

test('section title links', () => {
  assert.equal(boxLink('top-movies'), '#/movies?sort=popular');
  assert.equal(boxLink('top-series'), '#/series?sort=popular');
  assert.equal(boxLink('continue'), '#/myzapp/continue');
  assert.equal(boxLink('g:Talk'), '#/series?g=Talk');
  assert.equal(boxLink('g:Action'), '#/movies?g=Action');
  assert.equal(boxLink('charts'), null);
  assert.equal(boxLink('hero'), null);
});

test('contProg: next-up episodes and unknown durations have no bar', () => {
  assert.equal(contProg({ pos: 30, dur: 60 }), 0.5);
  assert.equal(contProg({ pos: 0, dur: 2500, next: true }), null);
  assert.equal(contProg({ pos: 300, dur: 2500, next: true }), null);
  assert.equal(contProg({ pos: 10, dur: 0 }), null);
  assert.equal(contProg(null), null);
});
