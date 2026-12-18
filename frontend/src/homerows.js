// Phase 2 TV Home rows + shared row helpers (pure: no DOM, no Svelte, no fetch; node --test homerows.test.js).
// Used by TvHome.svelte (TV only) and DashCatalog.svelte (desktop Catalog tab: tile / channel helpers).
// TV Home data (each source one cached server read, all in parallel on open):
//   tv     GET /api/tv/rows (device token: Continue watching + Live now + the profile's tvRows groups, kid-filtered
//          by the server; a browser in TV mode gets 403 -> Continue watching from /api/playback resume instead)
//   movies GET /api/vod/movies/row?sort=added (the grid query: kid age cap applied server side)
//   series GET /api/vod/series/row?sort=added (same)
//   mylist GET /api/vod/shelf?id=later (the profile's own Watch later list)
//   recs   GET /api/dvr/recordings (a kid profile gets kid OK rows only)
// Kid profile: movies / series / My list only when its cap allows that kind (else the server refuses anyway),
// recordings only kid OK ones, no Continue watching actions (remove / mark watched: refused for kids).
// 1.2.0.1: TV kids have Home too (App.svelte KIDPAGES); every source above is kid-capped by the server.
import { contProg, shortDur } from './catrows.js';
import { recPlayable } from './dvrcore.js';

// rows on the Home page (Recordings keeps its slot when it has items). 1.2.0.1: 6 -> 9 = every row there can be
// (Continue, Live now, Movies, Series, My list, 3 tvRows groups (profiles.py TVROWS_MAX), Recordings), so a
// chosen group row is never cut. Stays snappy: rows off screen skip layout (content-visibility), each renders a
// window of WIN0 cards (TvHome.svelte), images lazy; no extra read (the sources are the same 5).
export const ROWS_MAX = 9;
export const CARDS_MAX = 15; // cards per row
export const ROW_ORDER = ['continue', 'live', 'movies', 'series', 'mylist']; // then tvRows groups, then recordings

// ---------- shared helpers (DashCatalog too) ----------
/** Title page of a card ({kind, id, sid?}), null when there is none (episode without a series). */
export const infoHref = (c) =>
  c.kind === 'movie' ? `#/vod/movie/${c.id}` : c.kind === 'series' ? `#/vod/series/${c.id}` : c.sid ? `#/vod/series/${c.sid}` : null;
/** Tile-size backdrop (512 px, disk-cached) instead of the 1280 px billboard file. */
export const thumbOf = (u) => (u ? u.replace('/api/vod/image/backdrop/', '/api/vod/image/card/') : null);
/** The other way: a card backdrop -> its 1280 px billboard file (TV Home hero). Not a backdrop URL -> null. */
export const bigOf = (u) =>
  typeof u === 'string' && /\/api\/vod\/image\/(card|backdrop)\//.test(u) ? u.replace('/api/vod/image/card/', '/api/vod/image/backdrop/') : null;
/** Poster src of a card: the grid / row endpoints (/api/vod/movies|series[/row]) send the local poster id (an
 *  int, catalog.list), shelf / playback cards send a ready URL. -> URL or null. */
export const posterSrc = (p) =>
  typeof p === 'number' || (typeof p === 'string' && /^\d+$/.test(p))
    ? +p > 0
      ? `/api/vod/poster/${+p}`
      : null
    : typeof p === 'string' && p
      ? p
      : null;
/** Channel number as shown: 5, 5.1 ('' for none). */
export const chNum = (n) => (n == null ? '' : String(Number.isInteger(n) ? n : +n.toFixed(1)));
/** Link of a recent / now playing entry ({kind, id}): channel, movie or series page; null when unknown. */
export const chanHref = (c) =>
  c.id == null
    ? null
    : c.kind === 'live'
      ? `#/live/${c.id}`
      : c.kind === 'movie'
        ? `#/vod/movie/${c.id}`
        : c.kind === 'series'
          ? `#/vod/series/${c.id}`
          : null;
/** Lean shelf card -> static Shelf tile. */
export const tileOf = (c) => ({
  key: `${c.kind}:${c.id}`,
  kind: c.kind,
  id: c.id,
  name: c.name,
  year: c.year,
  rating: c.rating,
  genres: c.genres,
  tag: c.tag,
  poster: c.poster,
  backdrop: thumbOf(c.backdrop),
  href: infoHref(c),
});
/** OK on a channel: straight to the full-screen player (TV config ok_fullscreen) or the Live page on it. */
export const liveHref = (id, full) => `#/live/${id}${full ? '/full' : ''}`;

// ---------- TV Home ----------
/** What a profile may see. kid: the kid config ({mcap, tcap}) or null. */
export function capsOf(kid) {
  if (!kid) return { m: true, s: true, clear: true, kid: false };
  return { m: !!kid.mcap, s: !!kid.tcap, clear: false, kid: true };
}

/** Sources to read for this profile: [{key, url}] (kid: only the endpoints its caps allow). */
export function sourcesOf(kid) {
  const c = capsOf(kid);
  const out = [{ key: 'tv', url: '/api/tv/rows' }];
  if (c.m) out.push({ key: 'movies', url: '/api/vod/movies/row?sort=added' });
  if (c.s) out.push({ key: 'series', url: '/api/vod/series/row?sort=added' });
  if (c.m || c.s) out.push({ key: 'mylist', url: '/api/vod/shelf?id=later&page=0' });
  out.push({ key: 'recs', url: '/api/dvr/recordings' });
  return out;
}

const EPRE = /^S(\d+)E(\d+)(?: · (.*))?$/;
/** /api/playback resume rows -> the /api/tv/rows watch shape (browser in TV mode, no device token). */
export function watchFromResume(list) {
  const out = [];
  for (const r of list || []) {
    if ((r?.kind !== 'movie' && r?.kind !== 'episode') || r.id == null) continue;
    const x = { k: r.kind, id: r.id, t: r.name || '', pos: r.pos || 0, dur: r.dur || 0 };
    if (r.kind === 'episode') {
      if (r.sid) x.sid = r.sid;
      const m = EPRE.exec(r.sub || '');
      if (m) {
        x.s = +m[1];
        x.e = +m[2];
        if (m[3]) x.sub = m[3];
      } else if (r.sub) x.sub = r.sub;
      if (r.next) x.next = 1;
    }
    const bd = thumbOf(r.backdrop);
    if (bd) x.img = bd;
    else if (r.poster) x.img = r.poster;
    if (r.overview) x.ov = r.overview; // the hero's synopsis (/api/tv/rows: ov since 1.2.0.1)
    out.push(x);
  }
  return out;
}

const cap = (a) => (a.length > CARDS_MAX ? a.slice(0, CARDS_MAX) : a);
const progOf = (now, at) => (now && now.e > now.s ? Math.min(1, Math.max(0, (at - now.s) / (now.e - now.s))) : null);

// ---------- hero (the big billboard on top: what the focused card is) ----------
// h: {name, meta: [strings], ov (synopsis or ''), bd (1280 px backdrop or null), art (poster / logo URL for the
// no-backdrop look), logo (art is a logo: contained), prog (0..1 | null), play: {href, label, kind?, id?, rec?},
// info (href | null)}. Only what the row answers already carry: no extra read per card.
const nz = (a) => a.filter((v) => v !== '' && v != null && v !== false);
const stars = (r) => (r ? `\u2605 ${Math.round(r * 10) / 10}` : '');

function watchCard(x, t, clear) {
  const item = { kind: x.k, id: x.id, sid: x.sid ?? null };
  const left = x.next ? t('tvhome.nextEp') : x.dur > 0 ? t('tvhome.left', { time: shortDur(x.dur - x.pos) }) : '';
  const ep = x.s != null && x.e != null ? t('tvhome.ep', { s: x.s, e: x.e }) : '';
  const bd = x.bd || (x.ar === 1 ? null : bigOf(x.img));
  const h = {
    name: x.t || t('tvhome.untitled'),
    meta: nz([t(x.k === 'episode' ? 'tvhome.kSeries' : 'tvhome.kMovie'), ep, x.sub, x.k === 'movie' && x.dur > 0 ? shortDur(x.dur) : '', left]),
    ov: x.ov || '',
    bd,
    art: bd ? null : x.img || null,
    logo: false,
    prog: contProg({ pos: x.pos, dur: x.dur, next: x.next }),
    play: { href: `#/vod/${x.k}/${x.id}/play`, label: t(x.next ? 'tvhome.playNext' : 'tvhome.resume'), kind: x.k, id: x.id },
    info: infoHref(item),
  };
  return {
    h,
    key: `cw:${x.k}:${x.id}`,
    href: `#/vod/${x.k}/${x.id}/play`, // OK resumes at once (the hold menu has Details)
    info: infoHref(item),
    img: x.img || null,
    name: x.t || t('tvhome.untitled'),
    label: [ep, left].filter(Boolean).join(' · '),
    prog: contProg({ pos: x.pos, dur: x.dur, next: x.next }),
    item,
    clear,
  };
}

function chanCard(x, full, at, t) {
  const num = chNum(x.num);
  const prog = progOf(x.now, at);
  const h = {
    name: x.d ? x.n : x.n || '',
    meta: nz([t('tvhome.kLive'), x.d || (num ? `${num} ${x.n}` : ''), x.d ? '' : x.now?.t]),
    ov: x.nx?.t ? t('tvhome.upNext', { title: x.nx.t }) : '',
    bd: null,
    art: x.img || null,
    logo: true,
    prog,
    play: { href: liveHref(x.id, full), label: t('tvhome.watchLive') },
    info: full ? `#/live/${x.id}` : null, // not full: Play already opens the Live page on it
  };
  return {
    h,
    key: `ch:${x.id}`,
    href: liveHref(x.id, full),
    logo: x.img || null,
    name: x.d ? x.n : num ? `${num} ${x.n}` : x.n, // Live now: "A @ H 2-1" (channel + league below)
    label: x.d || x.now?.t || '',
    prog,
    live: !!(x.d || x.now),
  };
}

/** 1.2.0.1: series id -> its Continue watching episode ({k: 'episode', id, next?, s?, e?}) from the watch rows. */
function cwBySid(watch) {
  const m = new Map();
  for (const x of watch) if (x.k === 'episode' && x.sid != null && !m.has(x.sid)) m.set(x.sid, x);
  return m;
}

function titleCard(c, kind, t, cw) {
  const k = c.kind || kind;
  const info = infoHref({ kind: k, id: c.id });
  const ep = k === 'series' ? cw?.get(c.id) : null;
  const bd = bigOf(c.backdrop);
  const h = {
    name: c.name || '',
    meta: nz([
      t(k === 'movie' ? 'tvhome.kMovie' : 'tvhome.kSeries'),
      c.year,
      stars(c.rating),
      k === 'movie' && c.duration > 0 ? shortDur(c.duration) : '',
      k === 'series' && c.episodes > 0 ? t('tvhome.epsN', { n: c.episodes }) : '',
      ...(Array.isArray(c.genres) ? c.genres.slice(0, 2) : []),
    ]),
    ov: c.overview || '',
    bd,
    art: bd ? null : posterSrc(c.poster),
    logo: false,
    prog: null,
    // a movie plays at once (the player resumes a started one); a series plays its Continue watching episode
    // (resume / next up, 1.2.0.1: from the watch rows already read, no extra read), else opens its page
    play:
      k === 'movie'
        ? { href: `#/vod/movie/${c.id}/play`, label: t('tvhome.play'), kind: 'movie', id: c.id }
        : ep
          ? { href: `#/vod/episode/${ep.id}/play`, label: epLabel(ep, t), kind: 'episode', id: ep.id }
          : { href: info, label: t('tvhome.episodes') },
    info: k === 'movie' || ep ? info : null,
  };
  return {
    h,
    key: `${k}:${c.id}`,
    href: info,
    img: posterSrc(c.poster) || thumbOf(c.backdrop) || null, // Recently added rows: poster is an id, not a URL
    name: c.name || '',
    label: c.year ? String(c.year) : '',
  };
}

/** Hero Play label of a series' Continue watching episode: "Resume S1 E3" / "Play S1 E4" (next up); no S/E known:
 *  "Resume" / "Play next episode". */
const epLabel = (x, t) =>
  x.s != null && x.e != null ? t(x.next ? 'tvhome.playEp' : 'tvhome.resumeEp', { s: x.s, e: x.e }) : t(x.next ? 'tvhome.playNext' : 'tvhome.resume');

function recCard(r, t) {
  const now = r.status === 'recording';
  const prog = now && r.progress != null ? Math.min(1, Math.max(0, r.progress)) : null;
  const h = {
    name: r.title || t('tvhome.untitled'),
    meta: nz([t('tvhome.kRec'), r.sub, now ? t('tvhome.recNow') : '']),
    ov: '',
    bd: null,
    art: r.poster || null,
    logo: true,
    prog,
    play: { href: `#/vod/rec/${r.id}/play`, label: t('tvhome.play'), rec: r },
    info: '#/recordings',
  };
  return {
    h,
    key: `rec:${r.id}`,
    href: `#/vod/rec/${r.id}/play`,
    rec: r,
    logo: r.poster || null, // a Dispatcharr logo (programme / channel art): contained, not cropped
    name: r.title || t('tvhome.untitled'),
    label: now ? t('tvhome.recNow') : r.sub || '',
    prog,
    live: now,
  };
}

/**
 * Home rows in order, empty ones left out, at most ROWS_MAX (Recordings, when it has items, keeps the last slot),
 * at most CARDS_MAX cards each. d: {tv, watch?, movies, series, mylist, recs} (raw answers, null = not read or
 * failed). o: {kid (kid config or null), t (i18n), full (OK = full screen), at (epoch s for live progress),
 * gone (kind, id, sid) => true for a title just taken out of Continue watching}.
 * -> [{key, title, wide, cards}] (wide: 16:9 cards, else 2:3 posters).
 */
export function buildRows(d, o) {
  const { kid = null, t = (k) => k, full = true, at = Date.now() / 1000, gone = null } = o || {};
  const c = capsOf(kid);
  const rows = [];
  const add = (key, title, wide, cards) => cards.length && rows.push({ key, title, wide, cards: cap(cards) });

  const watch = (d?.tv?.watch ?? d?.watch ?? []).filter((x) => !(gone && gone(x.k, x.id, x.sid)));
  add('continue', t('tvhome.continue'), true, watch.map((x) => watchCard(x, t, c.clear)));
  const cw = cwBySid(watch);
  const tvRows = Array.isArray(d?.tv?.rows) ? d.tv.rows : [];
  const live = tvRows.find((r) => r?.k === 'live');
  add('live', t('tvhome.live'), true, (live?.items || []).map((x) => chanCard(x, full, at, t)));
  if (c.m) add('movies', t('tvhome.movies'), false, (d?.movies?.items || []).map((x) => titleCard(x, 'movie', t, cw)));
  if (c.s) add('series', t('tvhome.series'), false, (d?.series?.items || []).map((x) => titleCard(x, 'series', t, cw)));
  if (c.m || c.s) {
    const ok = (x) => (x.kind === 'movie' ? c.m : x.kind === 'series' ? c.s : false);
    add('mylist', t('tvhome.mylist'), false, (d?.mylist?.items || []).filter(ok).map((x) => titleCard(x, null, t, cw)));
  }
  for (const r of tvRows) {
    if (!r || r.k === 'live' || typeof r.k !== 'string') continue;
    add(r.k, r.name || '', true, (r.items || []).map((x) => chanCard(x, full, at, t)));
  }
  const recs = (d?.recs?.items || [])
    .filter((r) => recPlayable(r) && (!c.kid || r.kid_ok))
    .sort((a, b) => (b.start || 0) - (a.start || 0));
  const out = rows.slice(0, ROWS_MAX - (recs.length ? 1 : 0));
  if (recs.length) out.push({ key: 'recordings', title: t('tvhome.recordings'), wide: true, cards: cap(recs.map((r) => recCard(r, t))) });
  return out;
}

/**
 * The hero's first title (before any card has focus): the first Continue watching card, else the first card
 * with a backdrop (rows in order), else the first with poster art, else the first card. -> card or null.
 */
export function heroPick(rows) {
  const cw = rows?.[0]?.key === 'continue' ? rows[0].cards?.[0] : null;
  if (cw?.h) return cw;
  let art = null,
    any = null;
  for (const r of rows || [])
    for (const c of r.cards || []) {
      if (!c.h) continue;
      if (c.h.bd) return c;
      if (!art && c.h.art && !c.h.logo) art = c;
      any ||= c;
    }
  return art || any;
}
/** The card of key k in rows (the hero's title after a re-read), or null. */
export function cardOf(rows, k) {
  if (k == null) return null;
  for (const r of rows || []) for (const c of r.cards || []) if (c.key === k) return c;
  return null;
}
