<script>
  import { TV } from './tv.js'; // 1.1.4-dev1: no Server tab link on a TV
  // Dashboard Catalog tab: billboard, what plays now, what was watched, watch time. Boxes in the shared
  // layout engine (L from Dashboard: drag, resize, add/remove, lock, saved per tab).
  // Polls /api/playback (server-cached, local tables only) only while mounted and the page is visible;
  // the popular list (changes slowly) is asked for on the first poll and then once a minute.
  // Apple TV+ style (0.5): poster wall first billboard slide, wide Continue watching / Live TV cards
  // (WideRow), Top 10 movies / series (ranked Shelf), genre tiles (GenreTiles, lazy fetch), portrait
  // poster rows, section titles link to the full list when locked (catrows.boxLink).
  import { V, play, playHash, loadPlayed, clock as hms } from './vod.svelte.js';
  import { CW as CWV, contKey, hideCont, markWatched, openActs } from './watch.svelte.js';
  import { kindName, fromStart, infoOf, metaOf, artFirst, titleSlide, stable } from './slides.js';
  import BoxGrid from './BoxGrid.svelte';
  import Billboard from './Billboard.svelte';
  import Shelf from './Shelf.svelte';
  import SmartRow from './SmartRow.svelte';
  import { rows as smartRows } from './smartrows.svelte.js';
  import { shown as smartShown } from './smartrows.js';
  import ProfileFilter from './ProfileFilter.svelte';
  import { scopeQ, P as PF } from './profiles.svelte.js';
  import { t, tp } from './i18n.svelte.js';
  import WideRow from './WideRow.svelte';
  import GenreTiles from './GenreTiles.svelte';
  import { untrack } from 'svelte';
  import { emptyState } from './setup.js';
  import { epCode, contProg, shortDur, liveProg, topByKind, wallPosters, boxLink } from './catrows.js';
  loadPlayed(); // series Resume on the billboard uses the played marks (AerioTV too)

  let { L } = $props();
  const POLL = 5000;
  const POP_EVERY = 60000;
  let d = $state(null);
  let err = $state('');
  let clock = $state(Date.now() / 1000); // 1 s tick for the hero progress between polls

  $effect(() => {
    const q = scopeQ('&'); // activity filter: a change restarts the poll at once
    CWV.n; // Continue watching changed (removed / marked watched): same
    let timer = null;
    let ctl = null;
    let dead = false;
    let skew = 0;
    let popAt = 0;
    const tick = async () => {
      timer = null;
      if (dead || document.hidden) return;
      ctl = new AbortController();
      try {
        // untrack: this part runs inside the effect; reading d here made every answer restart the poll at
        // once (dev73 fix: a /api/playback request storm, ~250/s, instead of one per POLL)
        const pop = !untrack(() => d)?.popular || Date.now() - popAt > POP_EVERY;
        const r = await fetch(pop ? '/api/playback?pop=1' + q : '/api/playback' + (q && '?' + q.slice(1)), { signal: ctl.signal });
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        const j = await r.json();
        skew = j.now - Date.now() / 1000;
        if (j.popular) popAt = Date.now();
        else j.popular = d?.popular;
        d = j;
        clock = j.now;
        err = '';
      } catch (e) {
        if (e.name === 'AbortError') return;
        err = String(e.message || e);
      }
      if (!dead && !document.hidden) timer = setTimeout(tick, d && !d.ready ? 1500 : POLL);
    };
    const sec = setInterval(() => {
      if (!document.hidden && d?.playing.length) clock = Date.now() / 1000 + skew;
    }, 1000);
    const vis = () => {
      if (document.hidden) {
        clearTimeout(timer);
        timer = null;
        ctl?.abort();
      } else if (!timer) tick();
    };
    tick();
    document.addEventListener('visibilitychange', vis);
    return () => {
      dead = true;
      clearTimeout(timer);
      clearInterval(sec);
      ctl?.abort();
      document.removeEventListener('visibilitychange', vis);
    };
  });

  // ---------- formatting ----------
  const dur = (s) => {
    if (s == null) return '–';
    s = Math.max(0, Math.round(s));
    const h = Math.floor(s / 3600),
      m = Math.floor((s % 3600) / 60);
    return h ? `${h}h ${m}m` : m ? `${m}m` : `${s}s`;
  };
  const clockFmt = (s) => {
    s = Math.max(0, Math.round(s || 0));
    const h = Math.floor(s / 3600),
      m = Math.floor((s % 3600) / 60),
      x = s % 60;
    return `${h ? h + ':' + String(m).padStart(2, '0') : m}:${String(x).padStart(2, '0')}`;
  };
  const ago = (x) => {
    if (!x || !d) return '';
    const s = d.now - x;
    if (s < 3600) return t('dash.cat.minAgo', { n: Math.max(1, Math.round(s / 60)) });
    if (s < 86400) return t('dash.cat.hAgo', { n: Math.round(s / 3600) });
    const n = Math.round(s / 86400);
    return n === 1 ? t('dash.cat.yesterday') : tp('dash.cat.daysAgo', n);
  };
  const num = (x) => (x == null ? '–' : x.toLocaleString());
  const chNum = (n) => (n == null ? '' : String(Number.isInteger(n) ? n : +n.toFixed(1)));
  const dayName = (iso, long) =>
    new Date(iso + 'T12:00:00').toLocaleDateString(undefined, long ? { weekday: 'long', month: 'short', day: 'numeric' } : { month: 'short', day: 'numeric' });
  const hide = (e) => (e.currentTarget.style.visibility = 'hidden');

  const href = (c) =>
    c.id == null
      ? null
      : c.kind === 'live'
        ? `#/live/${c.id}`
        : c.kind === 'movie'
          ? `#/vod/movie/${c.id}`
          : c.kind === 'series'
            ? `#/vod/series/${c.id}`
            : null;
  // now-playing row: this browser's own title opens its player, others open the title page
  const heroHref = (p) => {
    if (p.kind === 'live') return p.id != null ? `#/live/${p.id}` : null;
    if (V.id === p.id && V.kind === p.kind) return `#/vod/${p.kind}/${p.id}/play`;
    if (p.kind === 'movie') return `#/vod/movie/${p.id}`;
    return p.sid ? `#/vod/series/${p.sid}` : null;
  };
  const MODE = { transcode: 'dash.cat.transcode', remux: 'dash.cat.remux', direct: 'dash.cat.direct' };

  // ---------- derived ----------
  const playing = $derived(d?.playing || []);
  const hero = $derived(playing[0]);
  const more = $derived(playing.slice(1));
  const prog = (p) => {
    if (!p) return null;
    if (p.kind === 'live') {
      const g = p.programme;
      if (!g) return null;
      const a = Date.parse(g.start) / 1000,
        b = Date.parse(g.end) / 1000;
      if (!(b > a)) return null;
      return { f: Math.min(1, Math.max(0, (clock - a) / (b - a))), l: t('dash.cat.of', { a: clockFmt(clock - a), b: clockFmt(b - a) }), left: t('catalog.left', { time: dur(b - clock) }) };
    }
    if (p.pos != null && p.dur) {
      const pos = Math.min(p.dur, p.pos);
      return { f: pos / p.dur, l: t('dash.cat.ofApprox', { a: clockFmt(pos), b: clockFmt(p.dur) }), left: t('catalog.left', { time: dur(p.dur - pos) }) };
    }
    return null;
  };
  const heroProg = $derived(prog(hero));

  const totals = $derived(d?.totals);
  const days = $derived(d?.days || []);
  const dayMax = $derived(Math.max(1, ...days.map((x) => x.secs)));
  // y ticks in whole hours (or 15 min steps for small values)
  const ticks = $derived.by(() => {
    const step = dayMax > 4 * 3600 ? Math.ceil(dayMax / 3 / 3600) * 3600 : dayMax > 3600 ? 3600 : 900;
    const out = [];
    for (let v = step; v <= dayMax; v += step) out.push(v);
    return out;
  });
  const yTop = $derived(Math.max(dayMax, ticks.at(-1) || 0));
  const heat = $derived(d?.heat || []);
  const heatMax = $derived(Math.max(1, ...heat.flat()));
  const WD = $derived(['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'].map((k) => t('dash.cat.wd.' + k)));
  const split = $derived.by(() => {
    const s = d?.split || {};
    const rows = [
      { k: 'live', l: t('catalog.box.live'), v: s.live || 0 },
      { k: 'movie', l: t('dash.movies'), v: s.movie || 0 },
      { k: 'episode', l: t('catalog.slide.episodes'), v: s.episode || 0 },
    ];
    const tot = rows.reduce((a, r) => a + r.v, 0);
    return { rows, t: tot };
  });
  const peak = $derived.by(() => {
    let best = null;
    heat.forEach((row, w) => row.forEach((v, h) => v > 0 && (!best || v > best.v) && (best = { w, h, v })));
    return best;
  });
  const hourLabel = (h) => new Date(2000, 0, 1, h).toLocaleTimeString(undefined, { hour: 'numeric' });

  // hover readouts (charts)
  let dayHover = $state(null);
  let heatHover = $state(null);

  const cat = $derived(d?.catalog || {});
  // dev73 friendly empty state (fresh install / nothing in Dispatcharr yet): null, 'building' or 'empty'
  const blank = $derived(emptyState(d));
  const pctOf = (a, b) => (b ? Math.round((100 * a) / b) : 0);
  const built = $derived(d?.index?.movies?.built_at);

  // ---------- billboard + continue / popular rows ----------
  const SLIDES_RES = 5;
  const SLIDES_MAX = 12;
  const resumeProg = (r) => ({ f: Math.min(1, r.pos / r.dur), left: t('catalog.left', { time: dur(r.dur - r.pos) }) });
  const resumeOf = (r) => (r.kind === 'episode' ? { kind: 'episode', id: r.id } : { kind: 'movie', id: r.id });
  // "Resume S3E18 12:05" / "Resume 41:20" (episode code from the row's "S3E18 · Title" label)
  const resumeLabel = (r) => {
    const code = r.kind === 'episode' ? /^S\d+E\d+$/.exec((r.sub || '').split(' · ')[0])?.[0] : '';
    return t('catalog.slide.resumeAt', { time: `${code ? code + ' ' : ''}${hms(r.pos)}` });
  };
  // tile-size backdrop (512 px, disk-cached) instead of the 1280 px billboard file
  const thumbOf = (u) => (u ? u.replace('/api/vod/image/backdrop/', '/api/vod/image/card/') : null);
  const resume = $derived(d?.resume || []);
  const popular = $derived(d?.popular || []);
  // Top 10: first 10 popular titles; the Map feeds the small TOP 10 badge on every row
  const top10 = $derived(popular.slice(0, 10));
  let topPrev = new Map(),
    topSig = '';
  const top = $derived.by(() => {
    const sig = top10.map((c) => `${c.kind}:${c.id}`).join(',');
    if (sig === topSig) return topPrev;
    topSig = sig;
    return (topPrev = new Map(top10.map((c, k) => [`${c.kind}:${c.id}`, k + 1])));
  });
  const tileOf = (c) => ({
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
    href: infoOf(c),
  });
  const topTiles = $derived(top10.map(tileOf));
  // Top 10 movies / series (popular has POP_N = 10 of each kind)
  const topMovies = $derived(topByKind(popular, 'movie').map(tileOf));
  const topSeries = $derived(topByKind(popular, 'series').map(tileOf));
  // Continue watching: wide cards, "S1, E3 · 41m left" + progress; a click opens the title page (Resume is
  // there), the more button: remove from the row / mark watched
  const contActs = (r) => [
    { label: t('watch.hide'), run: () => hideCont(...contKey(r)) },
    { label: t('watch.markWatched'), run: () => markWatched([{ kind: r.kind, id: r.id, sid: r.sid }], true) },
  ];
  const contMore = (r) => (btn) => openActs(btn, contActs(r));
  // TV long press on the card: Resume / details first (harmless if OK is still down), then the more actions
  const contHold = (r) => (card) => {
    const h = infoOf(r);
    openActs(card, [
      { label: t('watch.resume'), run: () => play(r.kind, r.id) },
      ...(h ? [{ label: t('watch.details'), run: () => (location.hash = h) }] : []),
      ...contActs(r),
    ]);
  };
  const contCards = $derived(
    resume.map((r) => {
      const ep = r.kind === 'episode' ? epCode(r.sub) : null;
      const left = r.next ? t('watch.nextEp') : r.dur ? t('catalog.left', { time: shortDur(r.dur - r.pos) }) : '';
      return {
        key: `${r.kind}:${r.id}`,
        href: infoOf(r) || playHash(r.kind, r.id),
        more: contMore(r),
        hold: contHold(r),
        img: thumbOf(r.backdrop) || r.poster,
        name: r.name || t('dash.cat.untitled'),
        label: [ep ? t('catalog.ep', ep) : '', left].filter(Boolean).join(' · '),
        prog: contProg(r),
      };
    }),
  );
  // Live TV: recent channels as wide cards (logo on the accent ground), what is on now + its progress
  const liveCards = $derived(
    (d?.recent_channels || []).map((c) => {
      const pr = liveProg(c.programme, d.now);
      return {
        key: `live:${c.id ?? c.name}`,
        href: href(c) || '#/live',
        logo: c.logo,
        name: c.number != null ? `${chNum(c.number)} ${c.name}` : c.name,
        label: pr ? c.programme.title : t('catalog.watched', { ago: ago(c.last) }),
        pill: pr ? t('catalog.live') : '',
        live: !!pr,
        prog: pr ? pr.f : null,
      };
    }),
  );
  // billboard poster wall (first slide): popular posters, the Top 10 rows' art (already cached)
  const wall = $derived(wallPosters([popular, resume], 40, 8));
  // same list on a poll with unchanged data -> same array, so the billboard keeps its slide and timer
  const keep = stable();
  const slides = $derived.by(() => {
    const out = [];
    const seen = new Set();
    if (wall.length) {
      const mc = cat.movies?.count,
        sc = cat.series?.count;
      out.push({
        key: 'wall',
        wall,
        eyebrow: t('catalog.wall.eyebrow'),
        name: t('catalog.wall.title'),
        overview: mc && sc ? t('catalog.wall.sub', { movies: num(mc), series: num(sc) }) : t('catalog.wall.subShort'),
        primary: { label: t('catalog.wall.movies'), href: '#/movies' },
        links: [{ label: t('catalog.wall.series'), href: '#/series' }],
      });
    }
    for (const r of resume.slice(0, SLIDES_RES)) {
      const sk = r.kind === 'episode' ? `series:${r.sid ?? 'e' + r.id}` : `movie:${r.id}`;
      seen.add(sk);
      out.push({
        key: `r:${r.kind}:${r.id}`,
        eyebrow: t('dash.cat.contKind', { kind: kindName(r.kind === 'episode' ? 'series' : 'movie') }),
        name: r.name || t('dash.cat.untitled'),
        sub: r.kind === 'episode' ? r.sub : '',
        meta: metaOf(r),
        overview: r.overview,
        backdrop: r.backdrop,
        poster: r.poster,
        prog: r.next ? null : resumeProg(r), // next up: the series' next episode, not started
        chips: [t('catalog.box.continue')],
        primary: { label: r.next ? t('catalog.slide.playEp', { ep: (r.sub || '').split(' · ')[0] }) : resumeLabel(r), ...resumeOf(r), href: playHash(r.kind, r.id) },
        alt: r.next ? null : fromStart(r.kind, r.id),
        info: infoOf(r),
      });
    }
    // popular: titles with a backdrop first (they make the better billboard), order kept otherwise
    const rank = (c) => top.get(`${c.kind}:${c.id}`);
    for (const c of artFirst(popular.filter((c) => !seen.has(`${c.kind}:${c.id}`)))) {
      if (out.length >= SLIDES_MAX) break;
      out.push(titleSlide(c, t('dash.cat.popKind', { kind: kindName(c.kind) }), [c.tag, rank(c) ? t('catalog.slide.topRank', { n: rank(c) }) : '']));
    }
    return keep(out);
  });
  let becN = $state([null, null, null]); // tiles per "because" row, null until loaded

  // chart geometry (viewBox units; the SVG scales to its box)
  const CW = 600,
    CH = 150,
    PL = 34,
    PB = 18,
    PT = 6;
  const bw = $derived((CW - PL) / Math.max(1, days.length));
  const by = (v) => CH - PB - ((CH - PB - PT) * v) / yTop;
  const barPath = (i, v) => {
    const x = PL + i * bw + 1,
      w = Math.max(1, bw - 2),
      y = by(v),
      b = CH - PB,
      r = Math.min(4, w / 2, b - y);
    if (v <= 0 || b - y < 0.5) return '';
    return `M${x},${b}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${b}Z`;
  };
</script>

{#snippet poster(src, label)}
  <div class="art">
    <span class="ph" aria-hidden="true">{(label || '?').slice(0, 1)}</span>
    {#if src}<img {src} alt="" loading="lazy" decoding="async" onerror={hide} />{/if}
  </div>
{/snippet}

{#snippet logo(src, label)}
  <div class="logo lift-art">
    <span class="ph" aria-hidden="true">{(label || '?').slice(0, 2)}</span>
    {#if src}<img {src} alt="" loading="lazy" decoding="async" onerror={hide} />{/if}
  </div>
{/snippet}

{#snippet link(h, cls, body, arg)}
  {#if h}<a class={cls} href={h}>{@render body(arg)}</a>{:else}<div class={cls}>{@render body(arg)}</div>{/if}
{/snippet}

<div class="cat">
  {#if err && !d}<p class="muted">{t('dash.cat.statsOff', { error: err })}</p>{/if}
  {#if !d}
    {#if !err}<div class="skel" aria-busy="true"></div>{/if}
  {:else if blank}
    <section class="blank" aria-live="polite">
      <h2>{t(blank === 'building' ? 'dash.cat.blank.buildTitle' : 'dash.cat.blank.title')}</h2>
      <p>{t(blank === 'building' ? 'dash.cat.blank.buildText' : 'dash.cat.blank.text')}</p>
      {#if blank === 'empty' && !TV}<p><a href="#/dashboard/server">{t('dash.cat.blank.check')}</a></p>{/if}
    </section>
  {:else}
    <BoxGrid {L} body={box} link={boxLink} />
  {/if}
</div>

{#snippet box(id)}
  {#if id === 'hero'}
    {#if slides.length}
      <Billboard {slides} tv />
    {:else}
      <p class="pad muted">{d.index?.movies?.built_at ? t('dash.cat.heroFill') : t('dash.cat.heroBuilding')}</p>
    {/if}
  {:else if id === 'nowplaying'}
    {#if hero}
      <div class="hero" role="group" aria-label={t('catalog.box.nowPlaying')}>
        {#if hero.backdrop}<img class="bd" src={hero.backdrop} alt="" decoding="async" onerror={hide} />{/if}
        <div class="shade"></div>
        <div class="hin">
          {#if hero.kind === 'live'}
            <div class="hlogo">{@render logo(hero.logo, hero.name)}</div>
          {:else}
            <div class="hposter">{@render poster(hero.poster, hero.series || hero.name)}</div>
          {/if}
          <div class="htext">
            <div class="eyebrow">
              <span class="pulse" aria-hidden="true"></span>{t('dash.cat.nowKind', { kind: hero.kind === 'live' ? t('catalog.box.live') : hero.kind === 'movie' ? t('catalog.slide.movie') : t('catalog.slide.episode') })}
            </div>
            <p class="htitle">
              {#if hero.kind === 'live' && hero.number != null}<span class="chn">{chNum(hero.number)}</span>{/if}
              {hero.kind === 'episode' ? hero.series : hero.name}
            </p>
            {#if hero.kind === 'episode' && hero.sub}<p class="hsub">{hero.sub}</p>{/if}
            {#if hero.kind === 'live' && hero.programme}<p class="hsub">{hero.programme.title}</p>{/if}
            {#if hero.kind === 'movie' && hero.year}<p class="hsub">{hero.year}</p>{/if}
            {#if heroProg}
              <div class="hprog" role="progressbar" aria-label={t('dash.cat.progress')} aria-valuemin="0" aria-valuemax="100" aria-valuenow={Math.round(heroProg.f * 100)}>
                <div style:width={`${heroProg.f * 100}%`}></div>
              </div>
              <div class="hpl"><span>{heroProg.l}</span><span>{heroProg.left}</span></div>
            {/if}
            <div class="chips">
              <span class="chip">Zapp</span>
              {#if hero.kind !== 'live'}<span class="chip">{MODE[hero.mode] ? t(MODE[hero.mode]) : hero.mode}</span>{/if}
              {#if hero.kind === 'live' && hero.viewers > 1}<span class="chip">{tp('dash.cat.viewers', hero.viewers)}</span>{/if}
              {#if hero.kind === 'live' && !hero.ready}<span class="chip">{t('dash.cat.starting')}</span>{/if}
              {#if hero.fail}<span class="chip bad">{hero.fail}</span>{/if}
              <span class="chip ghost">{t('dash.cat.forDur', { d: dur(clock - hero.since) })}</span>
            </div>
            {#if heroHref(hero)}<a class="cta" href={heroHref(hero)}>{hero.kind === 'live' ? t('dash.cat.openChannel') : V.id === hero.id && V.kind === hero.kind ? t('dash.cat.openPlayer') : t('dash.cat.openTitle')}</a>{/if}
          </div>
        </div>
      </div>
      {#if more.length}
        <div class="also">
          {#each more as p (p.kind + p.id)}
            {@render link(heroHref(p), 'mini', miniBody, p)}
          {/each}
        </div>
      {/if}
    {:else}
      <p class="pad idle"><span class="muted">{t('dash.cat.idle')}</span> <a href="#/live">{t('catalog.box.live')}</a> · <a href="#/movies">{t('dash.movies')}</a> · <a href="#/series">{t('dash.series')}</a></p>
    {/if}
  {:else if id === 'tiles'}
    <ProfileFilter />
    {#if totals}
      <div class="tiles">
        {#each [[t('dash.cat.today'), totals.today], [t('dash.cat.week'), totals.week], [t('catalog.box.days30'), totals.month], [t('dash.cat.allTime'), totals.all]] as [l, tv] (l)}
          <div class="tile">
            <span class="tl">{l}</span>
            <b>{dur(tv.secs)}</b>
            <span class="ts">{tp('dash.cat.plays', tv.plays, { n: num(tv.plays) })}</span>
          </div>
        {/each}
        <div class="tile">
          <span class="tl">{t('dash.cat.streak')}</span>
          <b>{tp('dash.cat.days', d.streak?.current || 0)}</b>
          <span class="ts">{t('dash.cat.best', { n: d.streak?.best || 0 })}</span>
        </div>
        <div class="tile">
          <span class="tl">{t('dash.cat.busiest')}</span>
          <b>{d.best_day ? dur(d.best_day.secs) : '–'}</b>
          <span class="ts">{d.best_day ? dayName(d.best_day.d) : t('dash.cat.noPlaysLow')}</span>
        </div>
      </div>
    {:else}{@render wait()}{/if}
  {:else if id === 'because'}
    {#each [0, 1, 2] as s (s)}
      <Shelf id="because" seed={s} {top} portrait hideEmpty oncount={(n) => (becN[s] = n)} />
    {/each}
    {#if becN.every((n) => n === 0)}<p class="muted small shelf-void">{t('dash.cat.becauseNone')}</p>{/if}
  {:else if id === 'smart'}
    <!-- dev111: the profile's saved smart rows, saved order; none (or all empty): the locked box hides -->
    {@const sr = smartShown(smartRows())}
    <div class="smartbox" class:shelf-void={!sr.length}>
      {#each sr as r (r.id)}<SmartRow row={r} />{/each}
      {#if !sr.length}<p class="muted small">{t('catalog.box.smartNone')}</p>{/if}
    </div>
  {:else if id === 'collections'}
    <Shelf id="collections" idle />
  {:else if id === 'trakt'}
    <!-- dev116: linked profiles only (P.trakt from /api/profiles); else nothing asked, the locked box hides -->
    {#if PF.trakt === 2}
      {#await import('./trakt.svelte.js') then T}<Shelf id="trakt" idList={T.TK} empty={t('catalog.box.traktNone')} idle />{/await}
    {:else}<p class="muted small shelf-void">{t('catalog.box.traktDesc')}</p>{/if}
  {:else if id === 'new' || id === 'added' || id.startsWith('g:')}
    <Shelf {id} {top} portrait />
  {:else if id === 'continue'}
    {#if contCards.length}
      <WideRow items={contCards} label={t('catalog.box.continue')} />
    {:else}{@render none(t('catalog.noResume'))}{/if}
  {:else if id === 'top-movies' || id === 'top-series'}
    {@const tops = id === 'top-movies' ? topMovies : topSeries}
    {#if tops.length}
      <Shelf items={tops} rank />
    {:else}{@render none(d.popular ? t('catalog.noTop') : t('dash.loading'))}{/if}
  {:else if id === 'genres'}
    <GenreTiles />
  {:else if id === 'popular'}
    {#if topTiles.length}
      <Shelf items={topTiles} rank />
    {:else}{@render none(d.popular ? t('catalog.noTop') : t('dash.loading'))}{/if}
  {:else if id === 'recent-channels'}
    {#if liveCards.length}
      <WideRow items={liveCards} label={t('catalog.box.live')} />
    {:else}{@render none(t('catalog.noLive'))}{/if}
  {:else if id === 'top-titles'}
    {#if d.top_titles?.length}
      <ol class="rank">
        {#each d.top_titles as c, i (c.kind + (c.id ?? c.name))}
          <li>{@render link(href(c), 'ritem', rankBody, { c, i, isCh: false })}</li>
        {/each}
      </ol>
    {:else}{@render none(t('dash.cat.noTitles'))}{/if}
  {:else if id === 'top-channels'}
    {#if d.top_channels?.length}
      <ol class="rank">
        {#each d.top_channels as c, i (c.id ?? c.name)}
          <li>{@render link(href(c), 'ritem', rankBody, { c, i, isCh: true })}</li>
        {/each}
      </ol>
    {:else}{@render none(t('dash.cat.noChannels'))}{/if}
  {:else if id === 'charts'}
    {#if d.ready}
      <p class="readout" aria-live="polite">
        {#if dayHover != null}<b>{dur(days[dayHover].secs)}</b> {dayName(days[dayHover].d, true)}{:else}<b>{dur(totals?.month.secs)}</b> {t('dash.cat.inTotal')}{/if}
      </p>
      <svg viewBox={`0 0 ${CW} ${CH}`} role="img" aria-label={t('dash.cat.chartAria', { n: days.length, peak: dur(dayMax) })} onpointerleave={() => (dayHover = null)}>
        {#each ticks as tk (tk)}
          <line class="gl" x1={PL} x2={CW} y1={by(tk)} y2={by(tk)} />
          <text class="ax" x={PL - 6} y={by(tk) + 3} text-anchor="end">{tk >= 3600 ? `${tk / 3600}h` : `${tk / 60}m`}</text>
        {/each}
        <line class="base" x1={PL} x2={CW} y1={CH - PB} y2={CH - PB} />
        {#each days as x, i (x.d)}
          <path class="bar" class:hl={dayHover === i} d={barPath(i, x.secs)} />
          {#if i % 7 === (days.length - 1) % 7}
            <text class="ax" x={PL + i * bw + bw / 2} y={CH - 4} text-anchor="middle">{i === days.length - 1 ? t('dash.cat.today') : dayName(x.d)}</text>
          {/if}
          <rect class="hit" x={PL + i * bw} y={PT} width={bw} height={CH - PB - PT} onpointerenter={() => (dayHover = i)} role="presentation" />
        {/each}
      </svg>
      <details>
        <summary>{t('dash.cat.table')}</summary>
        <table>
          <thead><tr><th>{t('dash.cat.day')}</th><th>{t('catalog.box.tiles')}</th></tr></thead>
          <tbody>
            {#each days.slice().reverse() as x (x.d)}<tr><td>{dayName(x.d, true)}</td><td>{dur(x.secs)}</td></tr>{/each}
          </tbody>
        </table>
      </details>
    {:else}{@render wait()}{/if}
  {:else if id === 'heatmap'}
    {#if d.ready}
      <p class="readout" aria-live="polite">
        {#if heatHover}<b>{dur(heat[heatHover.w][heatHover.h])}</b> {WD[heatHover.w]} {hourLabel(heatHover.h)}{:else if peak}{t('dash.cat.mostOften')} <b>{WD[peak.w]} {hourLabel(peak.h)}</b>{:else}{t('dash.cat.noPlays')}{/if}
      </p>
      <svg class="heat" viewBox="0 0 296 110" role="img" aria-label={peak ? t('dash.cat.heatAriaPeak', { peak: `${WD[peak.w]} ${hourLabel(peak.h)}` }) : t('dash.cat.heatAria')} onpointerleave={() => (heatHover = null)}>
        {#each heat as row, w (w)}
          <text class="ax" x="22" y={w * 13 + 10} text-anchor="end">{WD[w]}</text>
          {#each row as v, h (h)}
            <rect
              class="cell"
              class:hl={heatHover?.w === w && heatHover?.h === h}
              x={26 + h * 11 + 1}
              y={w * 13 + 1}
              width="9"
              height="11"
              rx="2"
              style:fill-opacity={v > 0 ? 0.18 + 0.82 * Math.sqrt(v / heatMax) : null}
              class:empty={v <= 0}
              onpointerenter={() => (heatHover = { w, h })}
              role="presentation"
            />
          {/each}
        {/each}
        {#each [0, 6, 12, 18] as h (h)}
          <text class="ax" x={26 + h * 11 + 1} y="104">{hourLabel(h)}</text>
        {/each}
      </svg>
    {:else}{@render wait()}{/if}
  {:else if id === 'split'}
    {#if d.ready}
      <ul class="split">
        {#each split.rows as r (r.k)}
          <li>
            <div class="sl"><span>{r.l}</span><span class="muted">{dur(r.v)} · {pctOf(r.v, split.t)}%</span></div>
            <div class="sbar"><div style:width={`${pctOf(r.v, split.t)}%`}></div></div>
          </li>
        {/each}
      </ul>
    {:else}{@render wait()}{/if}
  {:else if id === 'library'}
    <div class="strip" aria-label={t('catalog.box.library')}>
      <span><b>{num(cat.channels)}</b> {t('dash.kChannels')}</span>
      <span><b>{num(cat.movies?.count)}</b> {t('dash.kMovies')}{#if cat.movies?.count}<i> · {pctOf(cat.movies.tmdb, cat.movies.count)}% TMDB</i>{/if}</span>
      <span><b>{num(cat.series?.count)}</b> {t('dash.kSeries')}{#if cat.series?.count}<i> · {pctOf(cat.series.tmdb, cat.series.count)}% TMDB</i>{/if}</span>
      {#if built}<span class="muted">{t('dash.cat.indexAgo', { ago: ago(built) })}</span>{/if}
      {#if err}<span class="bad">{t('dash.updateFailed', { error: err })}</span>{/if}
    </div>
  {/if}
{/snippet}

{#snippet wait()}<p class="muted small">{t('dash.loading')}</p>{/snippet}
{#snippet none(msg)}<p class="muted small">{msg}</p>{/snippet}

{#snippet miniBody(p)}
  {#if p.kind === 'live'}{@render logo(p.logo, p.name)}{:else}{@render poster(p.poster, p.series || p.name)}{/if}
  <span class="mt"><b>{p.kind === 'episode' ? p.series : p.name}</b><small>{p.kind === 'episode' ? p.sub : p.kind === 'live' ? p.programme?.title || t('catalog.box.live') : t('catalog.slide.movie')} · {dur(clock - p.since)}</small></span>
{/snippet}

{#snippet rankBody({ c, i, isCh })}
  <span class="rn" aria-hidden="true">{i + 1}</span>
  {#if isCh}{@render logo(c.logo, c.name)}{:else}{@render poster(c.poster, c.name)}{/if}
  <span class="rt"><b>{c.name}</b><small>{dur(c.secs)} · {tp('dash.cat.plays', c.plays, { n: c.plays })}{c.kind === 'series' ? ` · ${t('dash.kSeries')}` : ''}</small></span>
{/snippet}

<style>
  /* No width cap: at 1920 the old 1500 px cap left a ~300 px dead strip right of the hero and rows
     (the hero itself stays at most 620 px tall) */
  .cat {
    max-width: none;
  }
  .blank {
    background: var(--surface);
    border-radius: var(--radius);
    padding: 28px 22px;
    margin: 8px 0;
    text-align: center;
  }
  .blank h2 {
    margin: 0 0 8px;
    font-size: 20px;
  }
  .blank p {
    margin: 6px auto 0;
    max-width: 52ch;
    color: var(--muted);
    line-height: 1.45;
  }
  .blank a {
    color: var(--accent);
  }
  .skel {
    height: 300px;
    border-radius: var(--radius);
    background: linear-gradient(90deg, var(--surface), var(--hover), var(--surface));
  }
  .small {
    font-size: 13px;
  }
  .pad {
    margin: 0;
    padding: 4px 14px 14px;
  }
  .idle a {
    color: var(--accent);
  }
  .muted {
    color: var(--muted);
  }
  .bad {
    color: #ff7a7a;
  }
  :global(html.light) .bad {
    color: #bf2727; /* 4.5:1+ on the light surfaces */
  }

  /* ---------- hero ---------- */
  .hero {
    position: relative;
    overflow: hidden;
    background: var(--surface);
    min-height: 220px;
    contain: layout paint;
  }
  .bd {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    max-width: none;
    object-fit: cover;
    object-position: center 25%;
  }
  .shade {
    position: absolute;
    inset: 0;
    background:
      linear-gradient(90deg, var(--surface) 0%, color-mix(in srgb, var(--surface) 82%, transparent) 38%, color-mix(in srgb, var(--surface) 30%, transparent) 75%, transparent 100%),
      linear-gradient(0deg, var(--surface) 0%, transparent 45%);
  }
  .hin {
    position: relative;
    display: flex;
    gap: 22px;
    align-items: flex-end;
    padding: 24px;
    min-height: inherit;
    box-sizing: border-box;
  }
  .hposter {
    width: 150px;
    flex: none;
  }
  .hlogo {
    width: 180px;
    flex: none;
  }
  .htext {
    min-width: 0;
    flex: 1 1 auto;
    max-width: 640px;
  }
  .eyebrow {
    display: flex;
    align-items: center;
    gap: 8px;
    font-size: 12px;
    font-weight: 600;
    letter-spacing: 0.06em;
    text-transform: uppercase;
    color: var(--muted);
  }
  .pulse {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: var(--accent);
    box-shadow: 0 0 0 0 var(--accent-soft);
    animation: pulse 2s ease-out infinite;
  }
  @keyframes pulse {
    70% {
      box-shadow: 0 0 0 8px transparent;
    }
  }
  @media (prefers-reduced-motion: reduce) {
    .pulse {
      animation: none;
    }
  }
  .htitle {
    font-weight: 700;
    margin: 6px 0 4px;
    font-size: clamp(22px, 3.4vw, 36px);
    line-height: 1.12;
    overflow-wrap: anywhere;
  }
  .hsub {
    margin: 0 0 8px;
    color: var(--muted);
    font-size: 15px;
  }
  .chn {
    font-variant-numeric: tabular-nums;
    color: var(--muted);
    font-weight: 500;
    margin-right: 0.4em;
  }
  .hprog {
    height: 4px;
    border-radius: 2px;
    background: color-mix(in srgb, var(--text) 18%, transparent);
    overflow: hidden;
    margin-top: 12px;
  }
  .hprog > div {
    height: 100%;
    background: var(--accent);
    border-radius: 2px;
    transition: width 1s linear;
  }
  .hpl {
    display: flex;
    justify-content: space-between;
    font-size: 12px;
    color: var(--muted);
    margin-top: 5px;
    font-variant-numeric: tabular-nums;
  }
  .chips {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    margin-top: 12px;
  }
  .chip {
    font-size: 12px;
    padding: 2px 9px;
    border-radius: 999px;
    background: var(--accent-soft);
    color: var(--text);
  }
  .chip.ghost {
    background: color-mix(in srgb, var(--text) 9%, transparent);
    color: var(--muted);
  }
  .cta {
    display: inline-block;
    margin-top: 16px;
    padding: 8px 18px;
    border-radius: 8px;
    background: var(--accent);
    color: var(--on-accent);
    font-weight: 650;
    text-decoration: none;
  }
  .cta:hover {
    filter: brightness(1.08);
  }
  .also {
    display: flex;
    flex-wrap: wrap;
    gap: 10px;
    padding: 0 14px 14px;
  }
  .mini {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 8px 12px 8px 8px;
    border-radius: 10px;
    background: var(--surface);
    border: 1px solid var(--border);
    color: inherit;
    text-decoration: none;
    max-width: 100%;
  }
  .mini :global(.art) {
    width: 36px;
  }
  .mini :global(.logo) {
    width: 64px;
  }
  .mt {
    display: flex;
    flex-direction: column;
    min-width: 0;
  }
  .mt b,
  .mt small {
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .mt small {
    color: var(--muted);
  }

  /* ---------- artwork boxes: fixed aspect, so no layout shift ---------- */
  .art,
  .logo {
    position: relative;
    border-radius: 8px;
    overflow: hidden;
    background: var(--hover);
    flex: none;
  }
  .art {
    aspect-ratio: 2 / 3;
  }
  .logo {
    aspect-ratio: 16 / 9;
    background: var(--panel, var(--hover));
  }
  .art img,
  .logo img {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    object-fit: cover;
  }
  .logo img {
    object-fit: contain;
    padding: 12%;
    box-sizing: border-box;
  }
  .ph {
    position: absolute;
    inset: 0;
    display: grid;
    place-items: center;
    font-size: 26px;
    font-weight: 700;
    color: var(--muted);
    opacity: 0.5;
    text-transform: uppercase;
  }
  .logo .ph {
    font-size: 18px;
  }

  /* ---------- tiles ---------- */
  .tiles {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(140px, 1fr));
    gap: 10px;
  }
  .tile {
    display: flex;
    flex-direction: column;
    gap: 2px;
    padding: 12px 14px;
    background: var(--panel, var(--hover));
    border: 1px solid var(--border);
    border-radius: var(--radius);
  }
  .tile b {
    font-size: 22px;
    font-variant-numeric: tabular-nums;
  }
  .tl,
  .ts {
    font-size: 12px;
    color: var(--muted);
  }

  /* ---------- rankings ---------- */
  .rank {
    list-style: none;
    margin: 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    gap: 6px;
  }
  .ritem {
    display: flex;
    align-items: center;
    gap: 12px;
    padding: 6px 10px 6px 4px;
    border-radius: 10px;
    color: inherit;
    text-decoration: none;
  }
  a.ritem:hover,
  a.ritem:focus-visible {
    background: var(--hover);
  }
  .rn {
    width: 34px;
    flex: none;
    text-align: right;
    font-size: 30px;
    font-weight: 800;
    line-height: 1;
    font-variant-numeric: tabular-nums;
    color: var(--muted);
    opacity: 0.55;
  }
  .ritem :global(.art) {
    width: 40px;
    border-radius: 5px;
  }
  .ritem :global(.logo) {
    width: 72px;
    border-radius: 5px;
  }
  .ritem :global(.ph) {
    font-size: 14px;
  }
  .rt {
    display: flex;
    flex-direction: column;
    min-width: 0;
  }
  .rt b {
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    font-weight: 600;
  }
  .rt small {
    color: var(--muted);
    font-variant-numeric: tabular-nums;
  }

  /* ---------- charts ---------- */
  .readout {
    margin: 0 0 8px;
    font-size: 13px;
    color: var(--muted);
    min-height: 1.3em;
    font-variant-numeric: tabular-nums;
  }
  .readout b {
    color: var(--text);
  }
  svg {
    display: block;
    width: 100%;
    height: auto;
    overflow: visible;
  }
  svg.heat {
    max-width: 720px;
  }
  .gl {
    stroke: var(--divider, var(--border));
    stroke-width: 1;
  }
  .base {
    stroke: var(--border);
    stroke-width: 1;
  }
  .ax {
    font-size: 9px;
    fill: var(--muted);
  }
  .bar {
    fill: var(--accent);
    opacity: 0.85;
  }
  .bar.hl {
    opacity: 1;
  }
  .hit {
    fill: transparent;
  }
  .hit:hover {
    fill: color-mix(in srgb, var(--text) 6%, transparent);
  }
  .cell {
    fill: var(--accent);
  }
  .cell.empty {
    fill: var(--hover);
  }
  .cell.hl {
    stroke: var(--text);
    stroke-width: 1.5;
  }
  details {
    margin-top: 6px;
    font-size: 12px;
    color: var(--muted);
  }
  summary {
    cursor: pointer;
  }
  table {
    border-collapse: collapse;
    margin-top: 6px;
    font-variant-numeric: tabular-nums;
  }
  td,
  th {
    text-align: left;
    padding: 2px 16px 2px 0;
  }
  .split {
    list-style: none;
    margin: 10px 0 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    gap: 14px;
  }
  .sl {
    display: flex;
    justify-content: space-between;
    gap: 8px;
    font-size: 13px;
    margin-bottom: 5px;
  }
  .sbar {
    height: 8px;
    border-radius: 4px;
    background: var(--hover);
    overflow: hidden;
  }
  .sbar > div {
    height: 100%;
    background: var(--accent);
    border-radius: 4px;
  }

  /* ---------- library strip ---------- */
  .strip {
    display: flex;
    flex-wrap: wrap;
    gap: 6px 22px;
    font-size: 13px;
    color: var(--muted);
  }
  .strip b {
    color: var(--text);
    font-variant-numeric: tabular-nums;
  }
  .strip i {
    font-style: normal;
  }

  @media (max-width: 560px) {
    .hin {
      padding: 16px;
      gap: 14px;
    }
    .hposter {
      width: 92px;
    }
    .hlogo {
      width: 110px;
    }
  }
  /* dev111: smart rows stacked; the locked box hides when every row came back empty */
  .smartbox {
    display: flex;
    flex-direction: column;
    gap: 16px;
  }
  :global(.grid.locked > section:has(.smartbox):not(:has(.sr:not(.gone)))) {
    display: none;
  }
</style>
