// node --test frontend/src/homerows.test.js
import test from 'node:test';
import assert from 'node:assert/strict';
import {
  buildRows,
  sourcesOf,
  capsOf,
  watchFromResume,
  infoHref,
  thumbOf,
  chNum,
  chanHref,
  tileOf,
  liveHref,
  posterSrc,
  bigOf,
  heroPick,
  cardOf,
  ROWS_MAX,
  CARDS_MAX,
} from './homerows.js';

const t = (k, v) => (v ? `${k}${JSON.stringify(v)}` : k);
const many = (n, f) => Array.from({ length: n }, (_, i) => f(i));
const ch = (id, extra = {}) => ({ id, n: `Ch ${id}`, num: id, img: `/api/logo/${id}`, ...extra });
const full = () => ({
  tv: {
    watch: [{ k: 'movie', id: 1, t: 'M1', pos: 60, dur: 600 }],
    rows: [
      { k: 'g:5', name: 'News', items: [ch(50)] },
      { k: 'live', name: 'Live now', items: [ch(9, { n: 'A @ H 1-0', d: 'Ch 9 · NBA' })] },
      { k: 'c:2', name: 'Faves', items: [ch(20)] },
      { k: 'g:6', name: 'Empty', items: [] },
    ],
  },
  movies: { items: [{ kind: 'movie', id: 11, name: 'Mov', year: 2024, poster: '/p/11' }] },
  series: { items: [{ kind: 'series', id: 12, name: 'Ser', poster: '/p/12' }] },
  mylist: { items: [{ kind: 'movie', id: 13, name: 'Later' }] },
  recs: { items: [] },
});

test('row order: continue, live, movies, series, my list, tvRows groups', () => {
  const rows = buildRows(full(), { t });
  assert.deepEqual(
    rows.map((r) => r.key),
    ['continue', 'live', 'movies', 'series', 'mylist', 'g:5', 'c:2'],
  );
  assert.equal(ROWS_MAX, 9); // 1.2.0.1: every row there can be (5 + 3 tvRows groups + Recordings)
  assert.equal(rows[0].wide, true);
  assert.equal(rows[2].wide, false);
});

test('empty rows are left out', () => {
  const d = full();
  d.tv.watch = [];
  d.series = null;
  d.mylist = { items: [] };
  const rows = buildRows(d, { t });
  assert.deepEqual(
    rows.map((r) => r.key),
    ['live', 'movies', 'g:5', 'c:2'],
  );
  assert.deepEqual(buildRows(null, { t }), []);
  assert.deepEqual(buildRows({}, { t }), []);
});

test('recordings row only when there is something to play; keeps the last slot', () => {
  const d = full();
  assert.ok(!buildRows(d, { t }).some((r) => r.key === 'recordings'));
  d.recs = { items: [{ id: 1, status: 'scheduled', title: 'Later' }, { id: 2, status: 'failed', title: 'X' }] };
  assert.ok(!buildRows(d, { t }).some((r) => r.key === 'recordings'));
  d.recs.items.push({ id: 3, status: 'completed', play: true, title: 'Done', start: 100 }, { id: 4, status: 'recording', title: 'Now', start: 200, progress: 0.5 });
  const rows = buildRows(d, { t });
  assert.equal(rows.length, 8);
  const rec = rows.at(-1);
  assert.equal(rec.key, 'recordings');
  assert.deepEqual(
    rec.cards.map((c) => c.key),
    ['rec:4', 'rec:3'],
  );
  assert.equal(rec.cards[0].href, '#/vod/rec/4/play');
  assert.equal(rec.cards[0].prog, 0.5);
});

test('1.2.0.1: ROWS_MAX cap still holds (Recordings keeps the last slot) and no chosen group row is cut', () => {
  const d = full();
  d.tv.rows.push({ k: 'g:7', name: 'Sport', items: [ch(70)] }, { k: 'g:8', name: 'Kids', items: [ch(80)] });
  d.recs = { items: [{ id: 3, status: 'completed', play: true, title: 'Done', start: 100 }] };
  const rows = buildRows(d, { t });
  assert.equal(rows.length, ROWS_MAX);
  assert.deepEqual(
    rows.map((r) => r.key),
    ['continue', 'live', 'movies', 'series', 'mylist', 'g:5', 'c:2', 'g:7', 'recordings'],
  );
  // the real maximum (profiles.py: 3 group rows + Live now) fits without a cut
  d.tv.rows = d.tv.rows.filter((r) => r.k !== 'g:8' && r.k !== 'g:6');
  assert.equal(buildRows(d, { t }).length, 9);
});

test('cards capped per row', () => {
  const d = full();
  d.movies.items = many(40, (i) => ({ kind: 'movie', id: i + 1, name: 'M' + i }));
  const r = buildRows(d, { t }).find((x) => x.key === 'movies');
  assert.equal(r.cards.length, CARDS_MAX);
});

test('kid: only the kinds its caps allow, kid-filtered endpoints', () => {
  assert.deepEqual(
    sourcesOf(null).map((s) => s.key),
    ['tv', 'movies', 'series', 'mylist', 'recs'],
  );
  assert.deepEqual(
    sourcesOf({ mcap: 'PG', tcap: null }).map((s) => s.key),
    ['tv', 'movies', 'mylist', 'recs'],
  );
  assert.deepEqual(
    sourcesOf({ mcap: null, tcap: null }).map((s) => s.key),
    ['tv', 'recs'],
  );
  assert.ok(sourcesOf({ mcap: 'G' }).find((s) => s.key === 'movies').url.startsWith('/api/vod/movies/row'));
  const d = full();
  d.mylist.items.push({ kind: 'series', id: 14, name: 'S' });
  const rows = buildRows(d, { t, kid: { mcap: 'PG', tcap: null } });
  assert.ok(!rows.some((r) => r.key === 'series'));
  assert.deepEqual(
    rows.find((r) => r.key === 'mylist').cards.map((c) => c.key),
    ['movie:13'],
  );
  assert.ok(!buildRows(d, { t, kid: { mcap: null, tcap: null } }).some((r) => ['movies', 'series', 'mylist'].includes(r.key)));
});

test('kid: recordings only kid OK, no Continue watching clear', () => {
  const d = full();
  d.recs = { items: [{ id: 3, status: 'completed', play: true, title: 'Done', kid_ok: false }] };
  const kid = { mcap: 'G', tcap: 'TV-Y' };
  assert.ok(!buildRows(d, { t, kid }).some((r) => r.key === 'recordings'));
  d.recs.items.push({ id: 5, status: 'completed', play: true, title: 'Ok', kid_ok: true });
  const rows = buildRows(d, { t, kid });
  assert.deepEqual(
    rows.find((r) => r.key === 'recordings').cards.map((c) => c.key),
    ['rec:5'],
  );
  assert.equal(rows[0].cards[0].clear, false);
  assert.equal(buildRows(d, { t })[0].cards[0].clear, true);
  assert.deepEqual(capsOf(kid), { m: true, s: true, clear: false, kid: true });
});

test('continue watching cards: play link, label, progress, gone filter', () => {
  const d = full();
  d.tv.watch = [
    { k: 'episode', id: 7, sid: 70, t: 'Show', s: 2, e: 3, pos: 0, dur: 0, next: 1 },
    { k: 'movie', id: 1, t: 'M1', pos: 300, dur: 600 },
  ];
  const cw = buildRows(d, { t })[0];
  assert.equal(cw.cards[0].href, '#/vod/episode/7/play');
  assert.equal(cw.cards[0].info, '#/vod/series/70');
  assert.equal(cw.cards[0].prog, null);
  assert.match(cw.cards[0].label, /tvhome\.ep.*tvhome\.nextEp/);
  assert.equal(cw.cards[1].prog, 0.5);
  const gone = buildRows(d, { t, gone: (k, id) => k === 'movie' && id === 1 })[0];
  assert.deepEqual(
    gone.cards.map((c) => c.key),
    ['cw:episode:7'],
  );
});

test('live cards: OK full screen per config, programme progress', () => {
  const d = full();
  d.tv.rows[0].items = [ch(50, { now: { t: 'News at 6', s: 100, e: 200 } })];
  const rows = buildRows(d, { t, full: true, at: 150 });
  const g = rows.find((r) => r.key === 'g:5').cards[0];
  assert.equal(g.href, '#/live/50/full');
  assert.equal(g.name, '50 Ch 50');
  assert.equal(g.label, 'News at 6');
  assert.equal(g.prog, 0.5);
  const lv = rows.find((r) => r.key === 'live').cards[0];
  assert.equal(lv.name, 'A @ H 1-0');
  assert.equal(lv.label, 'Ch 9 · NBA');
  assert.equal(buildRows(d, { t, full: false, at: 150 }).find((r) => r.key === 'live').cards[0].href, '#/live/9');
});

test('no Live now row when the profile turned it off', () => {
  const d = full();
  d.tv.rows = d.tv.rows.filter((r) => r.k !== 'live');
  assert.ok(!buildRows(d, { t }).some((r) => r.key === 'live'));
});

test('browser TV mode: Continue watching from /api/playback resume', () => {
  const w = watchFromResume([
    { kind: 'episode', id: 7, sid: 70, name: 'Show', sub: 'S1E2 · Pilot', pos: 10, dur: 100, backdrop: '/api/vod/image/backdrop/x.jpg' },
    { kind: 'movie', id: 1, name: 'M', pos: 5, dur: 50, poster: '/p' },
    { kind: 'live', id: 3 },
  ]);
  assert.deepEqual(w[0], { k: 'episode', id: 7, t: 'Show', pos: 10, dur: 100, sid: 70, s: 1, e: 2, sub: 'Pilot', img: '/api/vod/image/card/x.jpg' });
  assert.equal(w[1].img, '/p');
  assert.equal(w.length, 2);
  const rows = buildRows({ watch: w }, { t });
  assert.equal(rows[0].key, 'continue');
});

test('shared helpers', () => {
  assert.equal(infoHref({ kind: 'movie', id: 1 }), '#/vod/movie/1');
  assert.equal(infoHref({ kind: 'episode', id: 1 }), null);
  assert.equal(thumbOf('/api/vod/image/backdrop/a'), '/api/vod/image/card/a');
  assert.equal(thumbOf(null), null);
  assert.equal(chNum(5), '5');
  assert.equal(chNum(5.1), '5.1');
  assert.equal(chNum(null), '');
  assert.equal(chanHref({ kind: 'live', id: 3 }), '#/live/3');
  assert.equal(chanHref({ kind: 'live' }), null);
  assert.equal(tileOf({ kind: 'series', id: 2, name: 'S', backdrop: '/api/vod/image/backdrop/b' }).href, '#/vod/series/2');
  assert.equal(liveHref(4, true), '#/live/4/full');
  assert.equal(liveHref(4, false), '#/live/4');
});

// Bug (1.1.5-dev1): Recently added rows had no posters. /api/vod/movies|series/row (catalog.arow -> catalog.list)
// sends the local poster id as an int (no kind, no URL), and the card used it as the img src ("4321": a 404).
test('recently added rows: poster id from the grid row endpoints -> /api/vod/poster/<id>', () => {
  const movies = {
    count: 1834,
    index: true,
    items: [
      { id: 501, uuid: 'a1b2c3d4-0000-4000-8000-000000000501', name: 'Big Film', year: 2026, rating: 7.4, tmdb_id: 9001, poster: 4321, duration: 6840, nw: 1 },
      { id: 502, uuid: 'a1b2c3d4-0000-4000-8000-000000000502', name: 'No Art', year: 2025, rating: null, tmdb_id: null, poster: null, duration: null },
    ],
  };
  const series = {
    count: 412,
    index: true,
    items: [{ id: 77, uuid: 'b1b2c3d4-0000-4000-8000-000000000077', name: 'Show', year: 2024, rating: 8.1, tmdb_id: 1399, poster: 88, episodes: 24 }],
  };
  const mylist = { items: [{ kind: 'movie', id: 13, name: 'Later', poster: '/api/vod/poster/13' }] };
  const rows = buildRows({ movies, series, mylist }, { t });
  const by = Object.fromEntries(rows.map((r) => [r.key, r]));
  assert.equal(by.movies.cards[0].img, '/api/vod/poster/4321');
  assert.equal(by.movies.cards[0].href, '#/vod/movie/501');
  assert.equal(by.movies.cards[0].label, '2026');
  assert.equal(by.movies.cards[1].img, null);
  assert.equal(by.series.cards[0].img, '/api/vod/poster/88');
  assert.equal(by.series.cards[0].href, '#/vod/series/77');
  assert.equal(by.mylist.cards[0].img, '/api/vod/poster/13'); // shelf cards: a ready URL, kept as is
  assert.equal(posterSrc('15'), '/api/vod/poster/15');
  assert.equal(posterSrc(0), null);
  assert.equal(posterSrc(''), null);
  assert.equal(posterSrc(undefined), null);
  assert.equal(posterSrc('https://image.tmdb.org/t/p/w342/x.jpg'), 'https://image.tmdb.org/t/p/w342/x.jpg');
});

// 1.1.6 Apple TV style hero: every card carries its hero (h) from what the row answers already hold
test('hero: Continue watching card -> resume at once, 1280 px backdrop, meta, progress', () => {
  const d = full();
  d.tv.watch = [
    { k: 'episode', id: 7, sid: 70, t: 'Show', s: 2, e: 3, sub: 'Pilot', pos: 300, dur: 600, img: '/api/vod/image/card/s.jpg', ar: 0 },
    { k: 'movie', id: 1, t: 'M1', pos: 60, dur: 5400, img: '/api/vod/poster/9', ar: 1 },
  ];
  const [a, b] = buildRows(d, { t })[0].cards;
  assert.equal(a.h.bd, '/api/vod/image/backdrop/s.jpg');
  assert.equal(a.h.art, null);
  assert.deepEqual(a.h.play, { href: '#/vod/episode/7/play', label: 'tvhome.resume', kind: 'episode', id: 7 });
  assert.equal(a.h.info, '#/vod/series/70');
  assert.equal(a.h.prog, 0.5);
  assert.deepEqual(a.h.meta, ['tvhome.kSeries', 'tvhome.ep{"s":2,"e":3}', 'Pilot', 'tvhome.left{"time":"5m"}']);
  assert.equal(b.h.bd, null); // poster only: gradient + poster look
  assert.equal(b.h.art, '/api/vod/poster/9');
  assert.ok(b.h.meta.includes('1h 30m'));
  d.tv.watch = [{ k: 'episode', id: 8, t: 'S', next: 1, pos: 0, dur: 0 }];
  assert.equal(buildRows(d, { t })[0].cards[0].h.play.label, 'tvhome.playNext');
});

test('hero: titles, channels, recordings', () => {
  const d = full();
  d.movies.items = [{ id: 501, name: 'Big', year: 2026, rating: 7.43, poster: 4321, duration: 6840 }];
  d.series.items = [{ id: 77, name: 'Show', year: 2024, poster: 88, episodes: 24 }];
  d.mylist.items = [{ kind: 'movie', id: 13, name: 'Later', backdrop: '/api/vod/image/card/l.jpg', genres: ['Drama', 'War', 'X'], overview: 'Plot.' }];
  d.tv.watch = []; // a free slot for the group row next to Recordings
  d.recs = { items: [{ id: 4, status: 'recording', title: 'Now', sub: 'Ep', start: 200, progress: 0.5, poster: '/api/logo/3' }] };
  d.tv.rows[0].items = [ch(50, { now: { t: 'News', s: 100, e: 200 }, nx: { t: 'Weather', s: 200 } })];
  const by = Object.fromEntries(buildRows(d, { t, full: true, at: 150 }).map((r) => [r.key, r]));
  const m = by.movies.cards[0].h;
  assert.deepEqual(m.meta, ['tvhome.kMovie', 2026, '\u2605 7.4', '1h 54m']);
  assert.equal(m.art, '/api/vod/poster/4321');
  assert.deepEqual(m.play, { href: '#/vod/movie/501/play', label: 'tvhome.play', kind: 'movie', id: 501 });
  assert.equal(m.info, '#/vod/movie/501');
  const s = by.series.cards[0].h;
  assert.deepEqual(s.play, { href: '#/vod/series/77', label: 'tvhome.episodes' }); // nothing started: the series page
  assert.equal(s.info, null);
  assert.ok(s.meta.includes('tvhome.epsN{"n":24}'));
  const l = by.mylist.cards[0].h;
  assert.equal(l.bd, '/api/vod/image/backdrop/l.jpg');
  assert.equal(l.ov, 'Plot.');
  assert.deepEqual(l.meta.slice(-2), ['Drama', 'War']);
  const c = by['g:5'].cards[0].h;
  assert.equal(c.logo, true);
  assert.equal(c.play.href, '#/live/50/full');
  assert.equal(c.info, '#/live/50');
  assert.equal(c.ov, 'tvhome.upNext{"title":"Weather"}');
  assert.equal(c.prog, 0.5);
  const nf = buildRows(d, { t, full: false, at: 150 }).find((r) => r.key === 'g:5').cards[0].h;
  assert.equal(nf.play.href, '#/live/50'); // OK respects okFull
  assert.equal(nf.info, null);
  const r = by.recordings.cards[0].h;
  assert.equal(r.play.href, '#/vod/rec/4/play');
  assert.equal(r.play.rec.id, 4);
  assert.deepEqual(r.meta, ['tvhome.kRec', 'Ep', 'tvhome.recNow']);
});

test('hero: first pick and re-find', () => {
  const d = full();
  let rows = buildRows(d, { t });
  assert.equal(heroPick(rows).key, 'cw:movie:1'); // Continue watching first, even without a backdrop
  d.tv.watch = [];
  d.mylist.items = [{ kind: 'movie', id: 13, name: 'Later', backdrop: '/api/vod/image/card/l.jpg' }];
  rows = buildRows(d, { t });
  assert.equal(heroPick(rows).key, 'movie:13'); // first with a backdrop (live logos skipped)
  d.mylist.items = [];
  rows = buildRows(d, { t });
  assert.equal(heroPick(rows).key, 'movie:11'); // else first poster
  assert.equal(heroPick([]), null);
  assert.equal(cardOf(rows, 'series:12').name, 'Ser');
  assert.equal(cardOf(rows, 'nope'), null);
  assert.equal(cardOf(rows, null), null);
  assert.equal(bigOf('/api/vod/image/card/a.jpg'), '/api/vod/image/backdrop/a.jpg');
  assert.equal(bigOf('/api/vod/poster/3'), null);
  assert.equal(bigOf(null), null);
});

test('1.2.0.1 hero: a series with a Continue watching episode plays it (resume / next up), else its page', () => {
  const d = full();
  d.series.items = [
    { id: 77, name: 'Show' },
    { id: 78, name: 'Other' },
    { id: 79, name: 'Fresh' },
  ];
  d.mylist.items = [{ kind: 'series', id: 77, name: 'Show' }];
  d.tv.watch = [
    { k: 'episode', id: 901, sid: 77, t: 'Show', s: 1, e: 3, pos: 300, dur: 1200 },
    { k: 'episode', id: 950, sid: 78, t: 'Other', s: 2, e: 1, pos: 0, dur: 1500, next: 1 },
    { k: 'episode', id: 960, sid: 77, t: 'Show', s: 1, e: 2, pos: 10, dur: 1200 }, // older row: first one wins
    { k: 'episode', id: 970, t: 'No sid', pos: 5, dur: 100 },
  ];
  const by = Object.fromEntries(buildRows(d, { t }).map((r) => [r.key, r]));
  const [a, b, c] = by.series.cards.map((x) => x.h);
  assert.deepEqual(a.play, { href: '#/vod/episode/901/play', label: 'tvhome.resumeEp{"s":1,"e":3}', kind: 'episode', id: 901 });
  assert.equal(a.info, '#/vod/series/77'); // More info keeps the series page
  assert.deepEqual(b.play, { href: '#/vod/episode/950/play', label: 'tvhome.playEp{"s":2,"e":1}', kind: 'episode', id: 950 });
  assert.deepEqual(c.play, { href: '#/vod/series/79', label: 'tvhome.episodes' });
  assert.equal(c.info, null);
  assert.equal(by.mylist.cards[0].h.play.id, 901); // My list series too
  // no S/E on the watch row: plain labels
  d.tv.watch = [{ k: 'episode', id: 990, sid: 79, t: 'Fresh', pos: 0, dur: 100, next: 1 }];
  const f = buildRows(d, { t }).find((r) => r.key === 'series').cards[2].h;
  assert.deepEqual(f.play, { href: '#/vod/episode/990/play', label: 'tvhome.playNext', kind: 'episode', id: 990 });
  // a series just taken out of Continue watching (gone) goes back to its page
  const g = buildRows(d, { t, gone: (k, id, sid) => sid === 79 }).find((r) => r.key === 'series').cards[2].h;
  assert.equal(g.play.href, '#/vod/series/79');
  // kid: series rows only with a series cap; the same rule
  const kd = buildRows(d, { t, kid: { mcap: 0, tcap: 2 } }).find((r) => r.key === 'series').cards[2].h;
  assert.equal(kd.play.id, 990);
});

test('1.2.0.1 hero: /api/tv/rows watch items carry ov (synopsis) and bd', () => {
  const d = full();
  d.tv.watch = [
    { k: 'movie', id: 1, t: 'M1', pos: 60, dur: 600, img: '/api/vod/image/card/a.jpg', ar: 0, ov: 'A plot.' },
    { k: 'movie', id: 2, t: 'M2', pos: 60, dur: 600, img: '/api/vod/poster/2', ar: 1, bd: '/x/big.jpg' },
  ];
  const [a, b] = buildRows(d, { t }).find((r) => r.key === 'continue').cards.map((c) => c.h);
  assert.equal(a.ov, 'A plot.');
  assert.equal(a.bd, '/api/vod/image/backdrop/a.jpg');
  assert.equal(b.ov, '');
  assert.equal(b.bd, '/x/big.jpg');
  assert.equal(b.art, null);
});
