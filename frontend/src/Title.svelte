<script module>
  // Title page details by '<kind>:<id>' (this session): revisits render at once. Dropped after an index build
  // (VG.n, dev76), so a title Dispatcharr dropped or replaced is asked again.
  const cache = new Map();
  let cacheGen = 0;
  // dev135: a pending details body (TMDB or a due episode refresh still loading server side) is asked again after
  // these waits (ms), at most this often per page visit; the server never browser-caches a pending body
  const PEND = [1500, 4000, 10000];
  // Trailer ids TMDB gave titles without a stored one ('<kind>:<id>' -> id, '' = none), this session (dev83)
  const trFound = new Map();
</script>

<script>
  // Movie / series title page (own lazy chunk): backdrop, poster, facts, plot,
  // Play, cast row; series add seasons + episodes (own lazy chunk). Renders
  // the grid card data first (seed), details fill in.
  import { V, VG, seed, play, back, lastEp, PL, loadPlayed, resumeAt, clock, SRC } from './vod.svelte.js';
  import { follow } from './moved.js';
  import { untrack } from 'svelte';
  import { LT, loadLater, toggleLater } from './later.svelte.js';
  import { LK, loadLiked, toggleLiked } from './liked.svelte.js';
  import { markWatched, hideCont, openActs, isWatched } from './watch.svelte.js';
  import { t, tp } from './i18n.svelte.js';
  import { simId, seedOf, whenIdle } from './similar.js';
  import { warmTitle } from './warm.js';
  import { collHref, collUrl, collTiles, getColl } from './coll.js';
  import { TV } from './tv.js';
  import { pageChips, chipTitle } from './qbadge.js';
  import { S as ST } from './settings.svelte.js';
  import { P as LP, T as LT_, togglePlay as liveToggle } from './player.svelte.js';
  import { kidOf, P as PF } from './profiles.svelte.js';
  import { TK, loadTrakt, toggleTrakt } from './trakt.svelte.js'; // dev116 Trakt watchlist toggle
  import { gate, lookOk, manualOk } from './trgate.js';

  let { id, kind = 'movie' } = $props();
  // svelte-ignore state_referenced_locally (App remounts this page per id)
  const series = kind === 'series';
  // svelte-ignore state_referenced_locally
  const ck = `${kind}:${id}`;
  if (cacheGen !== VG.n) {
    cache.clear();
    cacheGen = VG.n;
  }

  let d = $state.raw(cache.get(ck) ?? null);
  let err = $state(0); // 0 | 404 | 1 (other)
  const error = $derived(!err ? '' : err === 404 ? t(series ? 'title.notFoundSeries' : 'title.notFoundMovie') : t('title.error'));
  let bgOn = $state(false);
  let bgBad = $state(false); // dev89: backdrop failed to load: the trailer does not wait for it
  const s = seed.get(ck);
  let fb = $state.raw(null); // index card (name, year, poster) the server sends with a failed details answer
  let tries = $state(0); // Retry re-runs the fetch

  $effect(() => {
    tries;
    if (cache.has(ck)) {
      const c = cache.get(ck); // an old id visited again this session: straight on to its new id
      if (c.id !== id && Number.isInteger(c.id)) untrack(() => follow(kind, id, c.id));
      if (!c.pending) return; // dev135: a body still filling (TMDB / episode refresh) is asked again
    }
    let alive = true;
    let again = 0; // dev135: re-asks of a pending body (server: TMDB slower than 1 s or a due episode refresh)
    let tm = 0;
    const get = () => fetch(`/api/vod/${series ? 'series' : 'movies'}/${id}/details`)
      .then(async (r) => {
        if (r.ok) return r.json();
        const j = r.status === 502 ? await r.json().catch(() => null) : null;
        if (alive && j?.basic) fb = j.basic;
        return Promise.reject(r.status);
      })
      .then((x) => {
        err = 0;
        if (!alive) return;
        cache.set(ck, x);
        // dev76: the server answered with the title's new id (Dispatcharr made it again): the route follows it,
        // the page remounts on the new id from this cache (no second request, never a "not found" flash)
        const nk = x.id !== id && Number.isInteger(x.id) ? `${kind}:${x.id}` : '';
        if (nk) cache.set(nk, x);
        const sd = { id: x.id ?? id, name: x.name, year: x.year, poster: x.poster };
        if (!seed.has(ck)) seed.set(ck, sd);
        if (nk && !seed.has(nk)) seed.set(nk, sd);
        d = x;
        if (nk) follow(kind, id, x.id);
        if (x.pending && again < PEND.length) tm = setTimeout(get, PEND[again++]);
      })
      .catch((e) => alive && !(again && d) && (err = e === 404 ? 404 : 1));
    get();
    return () => ((alive = false), clearTimeout(tm));
  });

  // More like this: rendered once details are in (no shift above it), its first page prefetched when the
  // browser is idle (shared Shelf page cache), so the row is ready before it scrolls into view
  // svelte-ignore state_referenced_locally
  const sim = simId(kind, id);
  let simN = $state(-1); // tiles in the row (-1: not loaded); 0 hides the section
  const hasD = $derived(!!d);
  $effect(() => {
    if (!hasD) return;
    return whenIdle(() => import('./Shelf.svelte').then((M) => M.getPage(sim, null, 0)).catch(() => {}));
  });
  const pick = (c) => seed.set(`${c.kind}:${c.id}`, seedOf(c));

  // Collection (movies, details.coll from the local index): chip under the facts + "In this collection" row above
  // More like this. The row's section (skeleton tiles) is there with the details, its parts land when the browser
  // is idle (GET /api/vod/collection, cached Body), so nothing below shifts. Current part ringed, finished dimmed.
  const dc = $derived(!series && d?.coll?.key ? d.coll : null);
  let coll = $state.raw(null); // collection answer; false = gone (404 / failed): section hidden
  $effect(() => {
    if (!dc) return;
    let alive = true;
    const stop = whenIdle(() =>
      getColl(collUrl(dc.key, dc.name))
        .then((x) => alive && (coll = x && x.parts?.length > 1 ? x : false))
        .catch(() => alive && (coll = false)),
    );
    return () => ((alive = false), stop());
  });
  const collRow = $derived(
    coll ? collTiles(coll.parts, id, d?.tmdb_id ?? null, PL.ok ? PL.d.m : null).map((p) => (p.cur ? { ...p, tag: t('coll.here') } : p)) : null,
  );

  // Watch later: saved set fetched once per session (tiny, alongside details), toggle is optimistic
  $effect(() => {
    loadLater();
    loadLiked();
  });
  const later = $derived(LT.has(kind, id));
  const liked = $derived(LK.has(kind, id)); // thumbs up: local Liked list, same design
  // dev116: Trakt watchlist toggle, only for a linked (never kid) profile; ids asked once, on first title page
  const trk = $derived(PF.trakt === 2 && !kidOf());
  $effect(() => {
    if (trk) loadTrakt();
  });
  const onTrakt = $derived(trk && TK.has(kind, id));

  // Series: Play picks up after the last episode started (here or, via the played marks, on AerioTV)
  const eps = $derived(d?.seasons ? d.seasons.flatMap((x) => x.eps.map((e) => ({ ...e, s: x.n }))) : []);
  const last = $derived.by(() => {
    V.id; // the player saves the last episode: re-read when it changes
    PL.d;
    return series ? lastEp(id) : null;
  });
  // played marks: on open and after the player closes (its last report lands a moment later)
  $effect(() => {
    V.id;
    loadPlayed();
    const tm = setTimeout(() => loadPlayed(true), 2000);
    return () => clearTimeout(tm);
  });
  const pm = $derived(series ? null : PL.d.m[id]);
  const next = $derived.by(() => {
    if (!eps.length) return null;
    const i = last ? eps.findIndex((e) => e.id === last.e) : -1;
    if (i < 0) return eps[0];
    return last.done && i + 1 < eps.length ? eps[i + 1] : eps[i];
  });
  const epLabel = (e) => (e.s ? t('title.ep', { s: e.s, n: e.n }) : t('title.special', { n: e.n }));
  const epPlaying = $derived(series && V.kind === 'episode' && eps.some((e) => e.id === V.id));
  // what Play / Resume / Play from start act on: the movie, the episode on in the player, else next
  const target = $derived(!series ? { kind: 'movie', id } : epPlaying ? { kind: 'episode', id: V.id } : next && { kind: 'episode', id: next.id });
  // in progress (played marks: Zapp + AerioTV): Resume at the saved spot, Play from start beside it
  const at = $derived(target && !playing ? resumeAt(target.kind, target.id) : 0);
  function playMain(fromStart = false) {
    trStop = true; // the trailer goes before the title starts
    if (target) play(target.kind, target.id, fromStart);
  }
  // More: watched / unwatched (movie, or every episode of the series), out of Continue watching
  // 1.1.2: the Continue watching item follows the server list (contset.js), not the resume spot: a hidden title
  // keeps its spot (so `at` stayed and the item never went), a series shown as next up has no spot at all.
  // Offline (list unknown): a movie with a resume spot counts as in it.
  const cwKind = $derived(series ? 'series' : 'movie');
  const warmCw = () => import('./contset.js').then((M) => M.contSet()).catch(() => {});
  async function more(e) {
    const el = e.currentTarget;
    const inCw = await import('./contset.js').then((M) => M.contHas(cwKind, id)).catch(() => null);
    if (!el.isConnected) return;
    const acts = [];
    if (!series) {
      const w = isWatched('movie', id);
      acts.push({ label: t(w ? 'watch.markUnwatched' : 'watch.markWatched'), run: () => markWatched([{ kind: 'movie', id }], !w) });
    } else if (eps.length) {
      const all = eps.map((e) => ({ kind: 'episode', id: e.id, sid: id }));
      acts.push({ label: t('watch.seriesWatched'), run: () => markWatched(all, true) });
      acts.push({ label: t('watch.seriesUnwatched'), run: () => markWatched(all, false) });
    }
    if (inCw ?? (!series && resumeAt('movie', id) > 0)) acts.push({ label: t('watch.hide'), run: () => hideCw() });
    if (series) acts.push({ label: t('title.refreshEps'), run: refreshEps });
    if (acts.length) openActs(el, acts);
  }
  async function hideCw() {
    rf = (await hideCont(cwKind, id)) ? t('watch.hidden') : t('watch.hideFail');
  }
  // Series: "Refresh episodes" = Dispatcharr asks the provider now (new episodes of a show airing this week);
  // the answer is the new details. Server limits it (one per series a minute): 429 says how long to wait.
  let rf = $state('');
  $effect(() => {
    id; // another title on the same page: its own status line
    rf = '';
  });
  async function refreshEps() {
    rf = t('title.refreshing');
    try {
      const r = await fetch(`/api/vod/series/${id}/refresh`, { method: 'POST' });
      if (r.status === 429) {
        const j = await r.json().catch(() => ({}));
        return (rf = t('title.refreshWait', { s: j.wait || 60 }));
      }
      if (!r.ok) throw r.status;
      const x = await r.json();
      const n = (x.episodes || 0) - eps.length;
      cache.set(ck, x);
      d = x;
      rf = n > 0 ? tp('title.refreshNew', n) : t('title.refreshSame');
    } catch {
      rf = t('title.refreshFail');
    }
  }
  // Source (provider) for what Play starts: the list loads when the browser is idle (lazy chunk)
  const srcBase = $derived(target ? `/api/vod/${target.kind === 'episode' ? 'episodes' : 'movies'}/${target.id}` : '');
  // the title plays now: the player switches itself (old stream stopped first, error shown there)
  const srcPick = $derived(
    playing && target
      ? (s) =>
          new Promise((ok, no) => {
            SRC.key = `${target.kind}:${target.id}`;
            SRC.acct = s.account;
            SRC.done = (err) => (err ? no(err) : ok());
            SRC.n++;
          })
      : undefined,
  );

  // Trailer (dev82): YouTube id in the details (Dispatcharr), played in the hero behind the shade (Trailer.svelte,
  // lazy chunk). Autoplay with sound ~1.5 s after the backdrop is in (or failed) and the browser is idle, when
  // the setting is on for this device, not a kid profile, no data saver, nothing playing (VOD or live).
  // Play / Resume / Stop / an error / a VOD or live start end it for this page visit; the Trailer button starts
  // it with sound. Off, kid or no id: no timer, no chunk, no listener.
  let trFb = $state(trFound.get(ck) || ''); // dev83: TMDB /videos answer (no stored id)
  const trId = $derived(d?.trailer || trFb);
  let trStop = $state(false); // no more autoplay on this visit
  let trMan = $state(false); // Trailer button: play now (with sound)
  let trBad = $state(false); // YouTube refused it (embed off / gone): button hidden
  let trReady = $state(false); // autoplay wait done
  let trHush = $state(false); // dev87: trailer playing + idle -> details faded (Trailer.svelte decides)
  // dev89: live counts only while a tile really plays (a stopped / failed tile no longer holds trailers off)
  const liveOn = $derived(!LP.off && !LP.paused && !!LP.ch && !LT_[LP.active]?.error);
  const trEnv = $derived({
    kid: !!kidOf(),
    vod: V.id != null,
    // dev138 (user rule): any playing live tile, muted or not, holds the trailer autoplay off (dev137 "heard" reverted)
    live: liveOn,
    hidden: false,
    on: TV ? ST.trailersTv : ST.trailers, // dev84: TV opt-in (Settings > Trailers on TV)
    saveData: !!navigator.connection?.saveData,
    stopped: trStop,
  });
  const trBase = $derived({ ...trEnv, id: trId });
  const trAuto = $derived(!trBad && gate(trBase));
  // No stored id: TMDB /videos once the page settled (TMDB data on the page). dev89: whenever trailers are on for
  // this device (lookOk), not only when it would autoplay now: movies (few stored ids) lost the trailer otherwise
  // dev135: TV WebView, data saver or a slow link: no lookup until the Trailer button asks (trAsk); web as before
  const trLazy = TV || !!navigator.connection?.saveData || /(^|-)[23]g$/.test(navigator.connection?.effectiveType || '');
  const trQ = () => `/api/vod/trailer?kind=${series ? 'series' : 'movie'}&tmdb=${d.tmdb_id}`;
  const trLook = () =>
    fetch(trQ())
      .then((r) => (r.ok ? r.json() : null))
      .then((j) => {
        if (!j) return '';
        trFound.set(ck, j.trailer || '');
        if (j.trailer) trFb = j.trailer;
        return j.trailer || '';
      });
  $effect(() => {
    if (trLazy) return;
    if (trId || !d?.tmdb || !d.tmdb_id || trFound.has(ck) || !lookOk(trEnv)) return;
    const stop = whenIdle(() => trLook().catch(() => {}));
    return stop;
  });
  const trCan = $derived(!trBad && (!TV || ST.trailersTv) && manualOk(trBase)); // Trailer button shown (TV: opted in)
  // dev135: lazy mode, no id yet: the button is there and looks the trailer up on press (none: button goes)
  const trAsk = $derived(
    trLazy && !trId && !trBad && !!d?.tmdb && !!d.tmdb_id && (!TV || ST.trailersTv) && !trEnv.kid && !trEnv.vod,
  );
  let trAsking = false;
  $effect(() => {
    if (!trAuto || trReady || !(bgOn || bgBad || !d?.backdrop)) return;
    let stop = () => {};
    const tm = setTimeout(() => (stop = whenIdle(() => (trReady = true), 1000)), 1500);
    return () => (clearTimeout(tm), stop());
  });
  const trShow = $derived(trCan && (trMan || (trAuto && trReady)));
  $effect(() => {
    if (trBase.vod || trBase.live) untrack(() => (trReady || trMan) && trEnd('busy')); // no comeback when it stops
  });
  function trEnd(why) {
    trMan = false;
    trStop = true;
    if (why === 'error') trBad = true;
  }
  function trToggle() {
    if (trShow) return trEnd('user');
    if (!trId && trAsk) {
      if (trAsking) return;
      trAsking = true;
      const known = trFound.get(ck);
      (known !== undefined ? Promise.resolve(known) : trLook())
        .then((x) => (x ? ((trStop = false), trLiveOff(), (trMan = true)) : (trBad = true)))
        .catch(() => (trBad = true))
        .finally(() => (trAsking = false));
      return;
    }
    trStop = false;
    trLiveOff();
    trMan = true;
  }
  // dev137: the Trailer button is there while a live tile plays (a background music channel hid every trailer);
  // pressing it pauses that tile first (muted or not: one sound), the hero trailer then owns the play / pause keys (trgate TRK)
  function trLiveOff() {
    if (trEnv.live && !LP.paused) liveToggle();
  }

  const img = (kind, p) => `/api/vod/image/${kind}/${p.replace(/^\//, '')}`;
  const name = $derived(d?.name ?? s?.name ?? fb?.name ?? '');
  const year = $derived(d?.year ?? s?.year ?? fb?.year);
  const rating = $derived(d?.rating ?? s?.rating ?? fb?.rating);
  const posterId = $derived(d?.poster ?? s?.poster);
  const poster = $derived(posterId ? `/api/vod/poster/${posterId}` : d?.poster_tmdb ? img('poster', d.poster_tmdb) : fb?.poster || '');
  const runtime = (m) => (!m ? '' : m >= 60 ? `${Math.floor(m / 60)}h ${m % 60 ? `${m % 60}m` : ''}`.trim() : `${m}m`);
  const years = $derived(
    series && year ? `${year}${d?.year_end ? `–${d.year_end}` : d?.status === 'Returning Series' ? '–' : ''}` : year,
  );
  const nSeasons = $derived(d?.seasons?.filter((x) => x.n > 0).length || 0);
  const facts = $derived(
    series
      ? [years, nSeasons && tp('title.seasons', nSeasons), d?.cert, ...(d?.networks || [])].filter(Boolean)
      : [year, runtime(d?.runtime), d?.cert].filter(Boolean),
  );
  const playing = $derived(series ? epPlaying : V.kind === 'movie' && V.id === id);
  // dev136 pre-warm: the title Play starts (movie / next or resume episode) gets its quick probe ~0.7 s after the
  // page settles, while nothing plays here (the server re-checks everything and skips a cached probe). Web only:
  // never TV or data saver. Leaving cancels it; Play keeps it (warm.js). One string key: re-renders cost nothing.
  const warmKey = $derived(
    !TV && !trEnv.saveData && d && target && !playing && !trEnv.vod && !liveOn ? `${target.kind}:${target.id}` : '',
  );
  $effect(() => {
    if (!warmKey) return;
    const [k, i] = warmKey.split(':');
    return warmTitle(k, +i, { idle: whenIdle });
  });
  const playText = $derived(
    playing
      ? t('title.resume')
      : at
        ? series
          ? t('title.resumeEpAt', { ep: next.s ? t('title.epShort', { s: next.s, n: next.n }) : t('title.special', { n: next.n }), time: clock(at) })
          : t('title.resumeAt', { time: clock(at) })
        : series && next && (last || next !== eps[0])
          ? t('title.playEp', { ep: epLabel(next) })
          : t('title.play'),
  );
  // TV: Down from the buttons row (no crew links under it) goes into the episodes at the picked season tab
  // (the spatial pick took the season menu button at the row's right end)
  function actDown(e) {
    if (e.key !== 'ArrowDown' || e.defaultPrevented || e.currentTarget.parentElement.querySelector('.crew a')) return;
    const el = document.querySelector('.eps .seasons .on') || document.querySelector('.eps ol .ep');
    if (!el) return;
    e.preventDefault();
    (window.zappTV?.focus || ((x) => x.focus()))(el);
  }
  // TV: the D-pad back up into the hero shows all of it (backdrop, title), not just the button row
  const heroTop = (e) => {
    const p = e.currentTarget.parentElement;
    if (p?.scrollTop) p.scrollTop = 0;
  };
</script>

<div class="page">
  <!-- svelte-ignore a11y_no_noninteractive_element_interactions (TV: focus into the hero scrolls to the top) -->
  <!-- dev94: trail = trailer on: the whole 16:9 frame at the top (contain, letterbox), buttons in a row under it -->
  <section class="hero" class:trail={trShow} class:hush={trHush && trShow} onfocusin={TV ? heroTop : undefined}>
    {#if d?.backdrop}
      <img class="bg" class:on={bgOn} src={img('backdrop', d.backdrop)} alt="" decoding="async" fetchpriority="high" onload={() => (bgOn = true)} onerror={() => (bgBad = true)} />
    {/if}
    <div class="shade"></div>
    <button class="back" onclick={() => back(series ? '#/series' : '#/movies')} aria-label={t('title.back')}>
      <svg viewBox="0 0 24 24"><path d="M15 5l-7 7 7 7" /></svg> {t('title.back')}
    </button>
    <div class="inner">
      <div class="poster">{#if poster}<img src={poster} alt="" decoding="async" />{/if}</div>
      <div class="info">
        <h1 title={d?.raw || undefined}>{name}{#each pageChips(d, s) as x}<span class="qb" title={x === 'SUB' ? t('badge.subsLong') : chipTitle(x)}>{x === 'SUB' ? t('badge.subs') : x}</span>{/each}</h1>
        <div class="facts">
          {#each facts as f, i}{#if i}<span class="dot">·</span>{/if}<span class:cert={f === d?.cert}>{f}</span>{/each}
          {#if rating}<span class="dot">·</span><span class="star">★ {rating}</span>{/if}
          {#if pm}<span class="dot">·</span><span class="seen">{pm[0] >= 1 ? t('title.watched') : t('title.pctWatched', { pct: Math.round(pm[0] * 100) })}</span>{/if}
        </div>
        {#if dc}
          <a class="collchip" href={collHref(dc)} aria-label={t('coll.chipAria', { name: dc.title || dc.name })}>
            {t('coll.chip', { name: dc.title || dc.name })}<span class="cn">{tp('coll.parts', dc.n)}</span>
          </a>
        {/if}
        {#if d?.genres?.length || d?.categories?.length}
          <div class="genres">
            {#each d.categories || [] as c}<a class="cat" href={`#/${series ? 'series' : 'movies'}?c=${encodeURIComponent(c)}`}>{c}</a>{/each}
            {#each d.genres || [] as g}<span>{g}</span>{/each}
          </div>
        {/if}
        {#if d?.tagline}<p class="tagline">{d.tagline}</p>{/if}
        {#if d?.plot}<p class="plot">{d.plot}</p>{:else if !d && !error}<p class="plot muted">{t('vodfilter.loading')}</p>{/if}
        {#if error}
          <p class="plot muted note" role="status">
            {error}
            {#if err !== 404}<button class="retry" onclick={() => tries++}>{t('player.retry')}</button>{/if}
          </p>
        {/if}
      </div>
      <!-- svelte-ignore a11y_no_static_element_interactions (TV D-pad: down into the episodes) -->
      <div class="actions" data-nav-list onkeydown={TV && series ? actDown : undefined}>
        <!-- the trailer's Pause / Mute lead the row (its frame is placed at the hero top by CSS) -->
        {#if trShow}
          {#await import('./Trailer.svelte') then M}
            <M.default id={trId} onend={trEnd} onhush={(h) => (trHush = h)} />
          {/await}
        {/if}
        <button class="play" data-nav-first onclick={() => playMain()} disabled={series && !eps.length}>
          <svg viewBox="0 0 24 24"><path d="M7 5l12 7-12 7z" /></svg>
          {playText}
        </button>
        {#if at || playing}
          <button class="play ghost" onclick={() => playMain(true)} title={t('title.fromStartTip')}>
            <svg viewBox="0 0 24 24"><path d="M5 5h2.5v14H5zM19 5L9 12l10 7z" /></svg>
            {t('title.fromStart')}
          </button>
        {/if}
        <button class="play ghost later" onclick={() => toggleLater(kind, id)} aria-pressed={later}
          aria-label={t('title.later')} title={later ? t('title.laterRemove') : t('title.laterSave')}>
          <span class="lt" class:off={later}>{t('title.laterAdd')}</span>
          <span class="lt" class:off={!later}>{t('title.laterIn')}</span>
        </button>
        <button class="play ghost like" class:on={liked} onclick={() => toggleLiked(kind, id)} aria-pressed={liked}
          aria-label={t('title.like')} title={liked ? t('title.likeRemove') : t('title.likeAdd')}>
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 10v10H3.5V10zM7 10l3.6-6.6a1.8 1.8 0 0 1 3.3 1.3L13 9.5h5.6a2 2 0 0 1 2 2.4l-1.3 6.4a2.2 2.2 0 0 1-2.1 1.7H7" /></svg>
        </button>
        {#if trk}
          <button class="play ghost trk" class:on={onTrakt} onclick={() => toggleTrakt(kind, id)} aria-pressed={onTrakt}
            aria-label={onTrakt ? t('title.traktRemove') : t('title.traktAdd')} title={onTrakt ? t('title.traktRemove') : t('title.traktAdd')}>
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 3.5h12v17l-6-4.2-6 4.2z" /></svg>
            {t('title.trakt')}
          </button>
        {/if}
        {#if trCan || trAsk}
          <button class="play ghost trailer" onclick={trToggle}
            title={trShow ? t('title.trailerStop') : t('title.trailerTip')}>
            {#if trShow}
              <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 6h10v12H7z" /></svg>
            {:else}
              <svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="5" width="18" height="14" rx="2" /><path d="M10 9l5 3-5 3z" /></svg>
            {/if}
            {trShow ? t('title.trailerStop') : t('title.trailer')}
          </button>
        {/if}
        {#if target}
          {#await import('./DlButton.svelte') then M}<M.default kind={target.kind} id={target.id} />{/await}
        {/if}
        {#if !series || eps.length || d}
          <button class="play ghost more" onclick={more} onpointerenter={warmCw} onfocus={warmCw} aria-label={t('watch.more')} title={t('watch.more')} aria-haspopup="menu">
            <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="5" cy="12" r="2" /><circle cx="12" cy="12" r="2" /><circle cx="19" cy="12" r="2" /></svg>
          </button>
        {/if}
        {#if series && d && !eps.length}<span class="muted">{t('title.noEps')}</span>{/if}
        {#if rf}<span class="muted" role="status">{rf}</span>{/if}
        {#if srcBase && d}
          {#await import('./SourcePick.svelte') then M}
            {#key srcBase}<M.default base={srcBase} page onpick={srcPick} />{/key}
          {/await}
        {/if}
      </div>
      {#if d?.directors?.length}
        <p class="crew">
          {series ? t('title.createdBy') : tp('title.directors', d.directors.length)}
          {#each d.directors as p, i}{#if i},&nbsp;{/if}<a href={`#/vod/person/${p.id}`}>{p.name}</a>{/each}
        </p>
      {/if}
    </div>
  </section>

  {#if series && d?.seasons?.length}
    {#await import('./Episodes.svelte') then M}
      <M.default sid={id} seasons={d.seasons} pick={next} playing={V.kind === 'episode' ? V.id : null} />
    {/await}
  {/if}

  {#if d?.cast?.length}
    <section class="cast">
      <h2>{t('title.cast')}</h2>
      <div class="row">
        {#each d.cast as c (c.id)}
          <a class="person" href={`#/vod/person/${c.id}`} title={c.name}>
            <div class="photo">
              {#if c.photo}<img src={img('profile', c.photo)} alt="" loading="lazy" decoding="async" />
              {:else}<span>{(c.name || '?').slice(0, 1)}</span>{/if}
            </div>
            <div class="pname">{c.name}</div>
            {#if c.role}<div class="role">{c.role}</div>{/if}
          </a>
        {/each}
      </div>
    </section>
  {/if}

  {#if dc && coll !== false}
    <section class="similar coll">
      {#await import('./Shelf.svelte') then M}
        <M.default items={collRow} wait={!collRow} title={t('coll.row')} portrait all={collHref(dc)} onpick={pick} />
      {/await}
    </section>
  {/if}

  {#if d}
    <section class="similar" class:none={simN === 0}>
      {#await import('./Shelf.svelte') then M}
        <M.default id={sim} title={t('similar.title')} portrait hideEmpty oncount={(n) => (simN = n)} onpick={pick} />
      {/await}
    </section>
  {/if}
</div>

<style>
  .page {
    margin: -16px;
    height: calc(100% + 32px);
    overflow-y: auto;
    overscroll-behavior: contain;
  }
  .hero {
    position: relative;
    min-height: min(72vh, 640px);
    display: flex;
    align-items: flex-end;
    overflow: hidden;
    isolation: isolate;
    container-type: inline-size;
    /* dev94: trailer frame height: full 16:9 of the hero width, capped so the buttons row under it fits on
       screen (--vh: 1dvh, TV divides it by its zoom in tv.css) */
    --trh: min(56.25cqw, calc(100 * var(--vh, 1dvh) - 112px));
  }
  .bg {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    object-fit: cover;
    object-position: center 20%;
    opacity: 0;
    transition: opacity 0.35s;
  }
  .bg.on {
    opacity: 1;
  }
  .shade,
  .shade::after {
    position: absolute;
    inset: 0;
  }
  .shade {
    background: linear-gradient(to top, var(--bg) 0%, color-mix(in srgb, var(--bg) 70%, transparent) 35%, transparent 75%);
  }
  /* the left shade (under the text) lifts with the details; the bottom one stays under the buttons */
  .shade::after {
    content: '';
    background: linear-gradient(to right, color-mix(in srgb, var(--bg) 85%, transparent) 0%, transparent 65%);
    transition: opacity 0.6s;
  }
  /* dev87: trailer playing + idle: the details fade (opacity / transform only: no layout move, still in the
     a11y tree; focus on one brings all back). dev94: the buttons row sits under the frame, never hides */
  .info,
  .poster,
  .shade,
  .back {
    transition:
      opacity 0.6s,
      transform 0.6s;
  }
  .hero.hush .info,
  .hero.hush .poster {
    opacity: 0;
    transform: translateY(12px);
    pointer-events: none;
  }
  .hero.hush .shade,
  .hero.hush .back {
    opacity: 0;
  }
  .hero.hush .back {
    pointer-events: none;
  }
  /* dev94 trail: the whole YouTube frame (Trailer.svelte .tr: 16:9, height --trh, centred) over a black band
     (the backdrop, contained, until the video is in), details over it bottom-left, buttons + crew under it */
  .hero.trail {
    display: block;
    min-height: 0;
  }
  .hero.trail .bg {
    inset: 0 0 auto;
    height: var(--trh);
    z-index: -3;
    object-fit: contain;
    background: #000;
  }
  .hero.trail .shade {
    inset: 0 0 auto;
    height: var(--trh);
    z-index: -1;
    background: linear-gradient(to top, rgb(0 0 0 / 0.7) 0%, transparent 45%);
  }
  .hero.trail .shade::after {
    background: linear-gradient(to right, rgb(0 0 0 / 0.6) 0%, transparent 55%);
  }
  .hero.trail .inner {
    grid-template-rows: var(--trh) auto auto;
    padding: 0 40px 20px;
    max-width: none;
  }
  .hero.trail .poster {
    display: none;
  }
  .hero.trail .info {
    grid-row: 1;
    grid-column: 1 / -1;
    align-self: end;
    max-width: 900px;
    padding-bottom: 20px;
    color: #fff;
  }
  .hero.trail .info :is(.facts, .tagline, .muted) {
    color: rgb(255 255 255 / 0.75);
  }
  .hero.trail .plot {
    display: -webkit-box;
    -webkit-box-orient: vertical;
    -webkit-line-clamp: 3;
    line-clamp: 3;
    overflow: hidden;
  }
  .hero.trail .actions {
    grid-row: 2;
    grid-column: 1 / -1;
    margin-top: 14px;
  }
  .hero.trail .crew {
    grid-row: 3;
    grid-column: 1 / -1;
  }
  @media (prefers-reduced-motion: reduce) {
    .info,
    .poster,
    .shade,
    .back,
    .shade::after {
      transition: none;
    }
    .hero.hush .info,
    .hero.hush .poster {
      transform: none;
    }
  }
  .back {
    position: absolute;
    top: 16px;
    left: 16px;
    z-index: 2;
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 6px 12px 6px 8px;
    color: var(--text);
    background: color-mix(in srgb, var(--surface) 70%, transparent);
    border: 1px solid var(--border);
    border-radius: 999px;
    font: inherit;
    font-size: 0.85rem;
    cursor: pointer;
    backdrop-filter: blur(6px);
  }
  .back:hover {
    background: var(--hover);
  }
  /* poster left over all rows; details, buttons, crew stacked on the right (dev94: buttons + crew out of
     .info so the trailer layout can move them under the frame) */
  .inner {
    position: relative;
    display: grid;
    grid-template-columns: 200px minmax(0, 1fr);
    align-items: end;
    column-gap: 28px;
    padding: 72px 40px 28px;
    max-width: 1200px;
  }
  .info,
  .actions,
  .crew {
    grid-column: 2;
  }
  .poster {
    grid-row: 1 / span 3;
    width: 200px;
    aspect-ratio: 2 / 3;
    border-radius: 10px;
    overflow: hidden;
    background: var(--block);
    box-shadow: 0 12px 32px rgba(0, 0, 0, 0.5);
  }
  .poster img {
    width: 100%;
    height: 100%;
    object-fit: cover;
    display: block;
  }
  .info {
    min-width: 0;
  }
  h1 {
    margin: 0 0 8px;
    font-size: clamp(1.6rem, 3.4vw, 2.8rem);
    line-height: 1.1;
  }
  .qb {
    display: inline-block;
    margin-left: 10px;
    padding: 0 6px;
    vertical-align: middle;
    border: 1px solid currentColor;
    border-radius: 4px;
    font-size: 0.45em;
    font-weight: 800;
    line-height: 1.5;
    opacity: 0.85;
  }
  .qb + .qb {
    margin-left: 6px;
  }
  .facts {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px;
    color: var(--muted);
    font-size: 0.92rem;
  }
  .cert {
    border: 1px solid var(--muted);
    border-radius: 4px;
    padding: 0 5px;
    font-size: 0.8rem;
  }
  .star {
    color: #f5c518;
  }
  :global(html.light) .star {
    color: #935400;
  }
  .seen {
    color: var(--accent);
  }
  .genres {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    margin-top: 10px;
  }
  .genres .cat {
    font-size: 0.78rem;
    padding: 3px 10px;
    border-radius: 999px;
    text-decoration: none;
    color: var(--accent);
    background: var(--accent-soft);
    border: 1px solid var(--accent);
  }
  .genres span {
    font-size: 0.78rem;
    padding: 3px 10px;
    border-radius: 999px;
    background: color-mix(in srgb, var(--surface) 75%, transparent);
    border: 1px solid var(--border);
  }
  .collchip {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    margin-top: 10px;
    padding: 4px 12px;
    border-radius: 999px;
    font-size: 0.85rem;
    font-weight: 600;
    color: var(--text);
    text-decoration: none;
    background: color-mix(in srgb, var(--surface) 75%, transparent);
    border: 1px solid var(--border);
  }
  .collchip:hover,
  .collchip:focus-visible {
    border-color: var(--accent);
    color: var(--accent);
  }
  .collchip .cn {
    font-weight: 400;
    color: var(--muted);
  }
  .tagline {
    margin: 14px 0 0;
    font-style: italic;
    color: var(--muted);
  }
  .plot {
    margin: 10px 0 0;
    max-width: 70ch;
    line-height: 1.5;
  }
  .note {
    display: flex;
    align-items: center;
    gap: 10px;
    font-size: 0.9rem;
  }
  .retry {
    padding: 4px 12px;
    font: inherit;
    color: var(--text);
    background: var(--block);
    border: 1px solid var(--border);
    border-radius: 999px;
    cursor: pointer;
  }
  .retry:hover {
    background: var(--block-hover);
  }
  .muted,
  :global(.play.dl + .muted) {
    color: var(--muted);
  }
  .actions {
    margin-top: 18px;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 10px;
  }
  /* :global(.play.dl) = DlButton.svelte, a lazy child that scoped styles do not reach */
  .play,
  :global(.play.dl) {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    box-sizing: border-box;
    min-height: 44px;
    padding: 10px 26px 10px 20px;
    font: inherit;
    font-weight: 600;
    color: var(--on-accent);
    background: var(--accent);
    border: 0;
    border-radius: 999px;
    cursor: pointer;
  }
  .play:hover,
  :global(.play.dl:hover) {
    filter: brightness(1.1);
  }
  .play.ghost,
  :global(.play.ghost.dl) {
    color: var(--text);
    background: color-mix(in srgb, var(--text) 14%, transparent);
  }
  .play:disabled {
    opacity: 0.5;
    cursor: default;
  }
  /* both labels share one grid cell: the width never changes when it flips */
  .later {
    display: inline-grid;
    padding: 10px 22px;
  }
  .later .lt {
    grid-area: 1 / 1;
    text-align: center;
  }
  .later .lt.off {
    visibility: hidden;
  }
  .like,
  .more {
    padding: 0;
    width: 44px;
    justify-content: center;
    border-radius: 50%;
  }
  .play.like svg {
    width: 20px;
    height: 20px;
    fill: none;
    stroke: currentColor;
    stroke-width: 2;
    stroke-linejoin: round;
  }
  .play.like.on svg,
  .play.trk.on svg {
    fill: currentColor;
  }
  .play.trk svg {
    fill: none;
    stroke: currentColor;
    stroke-width: 2;
    stroke-linejoin: round;
  }
  .actions .muted,
  .actions :global(.dl + .muted) {
    font-size: 0.85rem;
  }
  .play svg,
  :global(.play.dl svg) {
    fill: currentColor;
  }
  .play.more svg {
    width: 20px;
    height: 20px;
  }
  .crew {
    margin: 14px 0 0;
    font-size: 0.85rem;
    color: var(--muted);
  }
  .crew a,
  .person {
    color: var(--text);
    text-decoration: none;
  }
  .crew a:hover {
    text-decoration: underline;
  }
  .cast {
    padding: 8px 40px 32px;
  }
  .similar {
    padding: 0 40px 32px;
  }
  .similar.none {
    display: none;
  }
  h2 {
    font-size: 1.05rem;
    margin: 0 0 12px;
  }
  .row {
    display: grid;
    grid-auto-flow: column;
    grid-auto-columns: 112px;
    gap: 14px;
    overflow-x: auto;
    padding-bottom: 8px;
  }
  .photo {
    aspect-ratio: 2 / 3;
    border-radius: 8px;
    overflow: hidden;
    background: var(--block);
    display: grid;
    place-items: center;
    color: var(--muted);
    font-size: 1.6rem;
  }
  .photo img {
    width: 100%;
    height: 100%;
    object-fit: cover;
    display: block;
  }
  .person:hover .photo,
  .person:focus-visible .photo {
    outline: 2px solid var(--accent);
  }
  .pname {
    font-size: 0.82rem;
    margin-top: 6px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .role {
    font-size: 0.72rem;
    color: var(--muted);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  svg,
  :global(:where(.play.dl) svg) {
    width: 18px;
    height: 18px;
    fill: none;
    stroke: currentColor;
    stroke-width: 2;
    stroke-linecap: round;
    stroke-linejoin: round;
  }
  @media (max-width: 700px) {
    .page {
      height: auto;
    }
    .hero {
      min-height: 0;
    }
    .inner {
      grid-template-columns: minmax(0, 1fr);
      justify-items: start;
      padding: 64px 16px 20px;
    }
    .info,
    .actions,
    .crew {
      grid-column: 1;
      justify-self: stretch;
    }
    .poster {
      grid-row: auto;
      width: 140px;
      margin-bottom: 16px;
    }
    /* trail on a phone: frame on top, buttons, then the details under them (no room over the video), shown */
    .hero.trail .inner {
      grid-template-rows: var(--trh) auto auto auto;
      padding: 0 16px 20px;
    }
    .hero.trail .actions {
      grid-row: 2;
    }
    .hero.trail .info {
      grid-row: 3;
      align-self: start;
      padding: 14px 0 0;
      color: inherit;
    }
    .hero.trail .info :is(.facts, .tagline, .muted) {
      color: var(--muted);
    }
    .hero.trail .crew {
      grid-row: 4;
    }
    .hero.trail .shade {
      display: none;
    }
    .hero.hush .info {
      opacity: 1;
      transform: none;
      pointer-events: auto;
    }
    .cast,
    .similar {
      padding: 8px 16px 24px;
    }
  }
</style>
