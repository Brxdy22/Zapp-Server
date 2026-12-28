<script>
  // My Zapp (like Netflix "My List"): Continue watching (in progress, then recently watched), Watch
  // later, Liked titles and Favourite channels, as Netflix-style rows. Empty rows hide; a friendly note
  // shows when all are empty. Data: one /api/playback read on open (server-cached, local tables; again
  // when the player closes or the tab comes back), the shared Shelf cache for the later / liked rows,
  // the shared channel list + favourites (data.svelte.js). Nothing polls while the page sits still.
  import { V, play, playHash } from './vod.svelte.js';
  import { D, loadData } from './data.svelte.js';
  import Shelf from './Shelf.svelte';
  import { t, lazy } from './i18n.svelte.js';
  loadData();

  // row: '' = My Zapp home, else the View all page of continue | later | liked | channels, or history
  // (History.svelte, own lazy chunk: the watch history page)
  let { row = '' } = $props();
  const ROWS = $derived({ continue: t('catalog.box.continue'), later: t('title.later'), liked: t('mine.liked'), channels: t('mine.favs'), history: t('mine.history') });
  const view = $derived(ROWS[row] ? row : '');

  let d = $state.raw(null);
  let err = $state(false);
  let laterN = $state(null);
  let likedN = $state(null);

  $effect(() => {
    let dead = false;
    let timer = null;
    let tries = 0;
    let ctl = null;
    const load = async () => {
      timer = null;
      if (dead || document.hidden) return;
      ctl?.abort();
      ctl = new AbortController();
      try {
        const r = await fetch('/api/playback', { signal: ctl.signal });
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        const j = await r.json();
        if (dead) return;
        d = j;
        err = false;
        // first read after a restart: the server is still building its pieces
        if (!j.ready && ++tries < 5) timer = setTimeout(load, 1500);
      } catch (e) {
        if (e.name !== 'AbortError' && !dead) err = true;
      }
    };
    const vis = () => !document.hidden && !timer && load();
    load();
    document.addEventListener('visibilitychange', vis);
    return () => {
      dead = true;
      clearTimeout(timer);
      ctl?.abort();
      document.removeEventListener('visibilitychange', vis);
    };
  });
  // the player closed: its last position report lands a moment later, read again then
  let hadPlayer = false;
  $effect(() => {
    const on = !!V.id;
    if (on) return void (hadPlayer = true);
    if (!hadPlayer) return;
    hadPlayer = false;
    const tm = setTimeout(async () => {
      try {
        const r = await fetch('/api/playback');
        if (r.ok) d = await r.json();
      } catch {}
    }, 1500);
    return () => clearTimeout(tm);
  });

  const dur = (s) => {
    s = Math.max(0, Math.round(s || 0));
    const h = Math.floor(s / 3600),
      m = Math.floor((s % 3600) / 60);
    return h ? `${h}h ${m}m` : m ? `${m}m` : `${s}s`;
  };
  const ago = (at) => {
    if (!at || !d) return '';
    const s = d.now - at;
    if (s < 3600) return t('mine.agoMin', { n: Math.max(1, Math.round(s / 60)) });
    if (s < 86400) return t('mine.agoH', { n: Math.round(s / 3600) });
    const n = Math.round(s / 86400);
    return n === 1 ? t('mine.yesterday') : t('mine.agoDays', { n });
  };
  const thumbOf = (u) => (u ? u.replace('/api/vod/image/backdrop/', '/api/vod/image/card/') : null);
  const infoOf = (c) =>
    c.kind === 'movie' ? `#/vod/movie/${c.id}` : c.kind === 'series' ? `#/vod/series/${c.id}` : c.sid ? `#/vod/series/${c.sid}` : null;
  const onPlay = (e, kind, id) => {
    if (e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey) return;
    e.preventDefault();
    play(kind, id);
  };

  // Continue watching: in progress first (opens the player), then recently watched (opens the title)
  const cont = $derived.by(() => {
    if (!d) return [];
    const resume = d.resume || [];
    const seen = new Set(resume.map((r) => (r.kind === 'episode' ? `series:${r.sid}` : `movie:${r.id}`)));
    const out = resume.map((r) => ({
      key: `r:${r.kind}:${r.id}`,
      kind: r.kind,
      id: r.id,
      name: r.name,
      sub: r.kind === 'episode' ? (r.sub || '').split(' · ')[0] : '',
      year: r.year,
      genres: r.genres,
      href: playHash(r.kind, r.id),
      onclick: (e) => onPlay(e, r.kind, r.id),
      play: () => play(r.kind, r.id),
      info: infoOf(r),
      poster: r.poster,
      backdrop: thumbOf(r.backdrop),
      prog: r.dur ? Math.min(1, Math.max(0, r.pos / r.dur)) : null,
      meta: [r.kind === 'episode' && r.sub ? r.sub : '', r.dur ? t('catalog.left', { time: dur(r.dur - r.pos) }) : ''].filter(Boolean).join(' · ') || t('mine.movie'),
    }));
    for (const c of d.recent_titles || []) {
      if (c.id == null || seen.has(`${c.kind}:${c.id}`)) continue;
      const h = infoOf(c) || undefined;
      out.push({
        key: `w:${c.kind}:${c.id}`,
        kind: c.kind,
        id: c.id,
        name: c.name,
        year: c.year,
        href: h,
        info: h,
        poster: c.poster,
        backdrop: thumbOf(c.backdrop),
        meta: [c.kind === 'series' && c.sub ? c.sub : '', ago(c.last)].filter(Boolean).join(' · '),
      });
    }
    return out;
  });

  // Favourite channels, in their saved (Dispatcharr synced) order; opens the channel in Live
  const byId = $derived(new Map(D.channels.map((c) => [c.id, c])));
  const favs = $derived(D.favs.map((i) => byId.get(i)).filter(Boolean));
  const chNum = (n) => (n == null ? '' : String(Number.isInteger(n) ? n : +n.toFixed(1)));
  const hide = (e) => (e.currentTarget.style.visibility = 'hidden');

  // Live link inside translated sentences ({@html}: catalogue text is bundled, not user input)
  const liveLink = $derived(`<a href="#/live">${t('catalog.live')}</a>`);
  const contDone = $derived(!!d || err);
  const favDone = $derived(D.loaded || !!D.error);
  const allEmpty = $derived(contDone && favDone && !cont.length && laterN === 0 && likedN === 0 && !favs.length);
</script>

<div class="my">
  {#if view}
    <div class="vh">
      <a class="bk" href="#/myzapp" aria-label={t('mine.back')}>
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M15 5l-7 7 7 7" /></svg> {t('mine.title')}
      </a>
      <h1>{ROWS[view]}</h1>
    </div>
    {#key view}
      {#if view === 'continue'}
        {#if cont.length}<Shelf items={cont} grid />{:else if contDone}<p class="muted">{t('mine.nothing')}</p>{/if}
      {:else if view === 'later'}
        <Shelf id="later" grid empty={t('mine.noLater')} />
      {:else if view === 'liked'}
        <Shelf id="liked" grid empty={t('mine.noLiked')} />
      {:else if view === 'history'}
        {#await lazy(import('./History.svelte'), 'hist', 'watch') then M}<M.default />{/await}
      {:else if favs.length}
        <div class="scroller wrapall" data-nav-list>
          {@render chans(favs)}
        </div>
      {:else if favDone}
        <p class="muted">{@html t('mine.noFavs', { live: liveLink })}</p>
      {/if}
    {/key}
  {:else}
    <div class="vh">
      <h1>{t('mine.title')}</h1>
      <a class="go hist" href="#/myzapp/history">{t('mine.history')}</a>
    </div>

    {#if cont.length}
      <section><Shelf items={cont} title={ROWS.continue} all="#/myzapp/continue" /></section>
    {/if}
    {#await import('./Downloads.svelte') then M}<M.default />{/await}
    <section><Shelf id="later" title={ROWS.later} all="#/myzapp/later" hideEmpty oncount={(n) => (laterN = n)} /></section>
    <section><Shelf id="liked" title={ROWS.liked} all="#/myzapp/liked" hideEmpty oncount={(n) => (likedN = n)} /></section>

    {#if favs.length}
      <section class="chs">
        <div class="hd"><h3>{ROWS.channels}</h3><a class="all" data-nav-skip href="#/myzapp/channels">{t('shelf.viewAll')}</a></div>
        <div class="scroller" data-nav-list>
          {@render chans(favs)}
        </div>
      </section>
    {/if}

    {#if allEmpty}
      <div class="empty">
        <p class="big">{t('mine.empty')}</p>
        <p class="muted">
          {@html t('mine.emptyHint', { later: `<b>${t('title.laterAdd')}</b>`, live: liveLink })}
        </p>
        <p><a class="go" href="#/movies">{t('catalog.wall.movies')}</a> <a class="go" href="#/series">{t('catalog.wall.series')}</a></p>
      </div>
    {/if}
  {/if}
</div>

{#snippet chans(list)}
  {#each list as c (c.id)}
    <a class="ccard" href={`#/live/${c.id}`}>
      <div class="logo">
        <span class="ph" aria-hidden="true">{(c.name || '?').slice(0, 2)}</span>
        {#if c.logo_id}<img src={`/api/logo/${c.logo_id}`} alt="" loading="lazy" decoding="async" onerror={hide} />{/if}
      </div>
      <span class="pn">{#if c.number != null}<span class="chn">{chNum(c.number)}</span>{/if}{c.name}</span>
    </a>
  {/each}
{/snippet}

<style>
  /* own scroller like the other pages (main clips; phones scroll the document instead) */
  .my {
    height: 100%;
    overflow-y: auto;
    overscroll-behavior: contain;
    box-sizing: border-box;
    padding: 20px 24px 40px;
    display: flex;
    flex-direction: column;
    gap: 22px;
    min-width: 0;
  }
  h1 {
    margin: 0;
    font-size: 1.5rem;
  }
  section {
    min-width: 0;
  }
  section:has(:global(.gone)) {
    display: none;
  }
  .hd {
    display: flex;
    align-items: baseline;
    gap: 14px;
    margin: 0 0 8px;
  }
  .hd h3 {
    margin: 0;
  }
  .all {
    font-size: 13px;
    font-weight: 600;
    color: var(--muted);
    text-decoration: none;
  }
  .all:hover,
  .all:focus-visible {
    color: var(--accent);
  }
  .vh {
    display: flex;
    align-items: center;
    gap: 16px;
    flex-wrap: wrap;
  }
  .bk {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    font-size: 13px;
    font-weight: 600;
    color: var(--muted);
    text-decoration: none;
  }
  .bk:hover {
    color: var(--accent);
  }
  .bk svg {
    width: 16px;
    height: 16px;
    fill: none;
    stroke: currentColor;
    stroke-width: 2;
  }
  .wrapall {
    flex-wrap: wrap;
    overflow: visible;
    row-gap: 18px;
  }
  h3 {
    margin: 0 0 8px;
    font-size: clamp(16px, 1.5vw, 20px);
    font-weight: 700;
  }
  .scroller {
    display: flex;
    gap: 14px;
    overflow-x: auto;
    overscroll-behavior-x: contain;
    scroll-snap-type: x proximity;
    /* room for the lift (-3px) + 2px focus ring, which overflow-x:auto would clip; margin cancels the layout shift */
    padding: 8px 8px 10px;
    margin: -6px -8px 0;
    scroll-padding-inline: 8px;
    scrollbar-width: thin;
  }
  .ccard {
    flex: none;
    width: 180px;
    display: flex;
    flex-direction: column;
    gap: 3px;
    color: inherit;
    text-decoration: none;
    scroll-snap-align: start;
  }
  .logo {
    position: relative;
    aspect-ratio: 16 / 9;
    margin-bottom: 5px;
    border-radius: 8px;
    overflow: hidden;
    background: var(--panel, var(--hover));
    transition: transform 0.15s ease, box-shadow 0.15s ease;
  }
  a.ccard:hover .logo,
  a.ccard:focus-visible .logo {
    transform: translateY(-3px);
    box-shadow: 0 0 0 2px var(--accent);
  }
  .logo img {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    object-fit: contain;
    padding: 12%;
    box-sizing: border-box;
  }
  .ph {
    position: absolute;
    inset: 0;
    display: grid;
    place-items: center;
    font-size: 18px;
    font-weight: 700;
    color: var(--muted);
    opacity: 0.5;
    text-transform: uppercase;
  }
  .pn {
    font-size: 13px;
    font-weight: 600;
    line-height: 1.25;
    display: -webkit-box;
    -webkit-line-clamp: 2;
    line-clamp: 2;
    -webkit-box-orient: vertical;
    overflow: hidden;
  }
  .chn {
    margin-right: 6px;
    color: var(--muted);
    font-variant-numeric: tabular-nums;
  }
  .empty {
    max-width: 560px;
    margin: 40px auto;
    text-align: center;
  }
  .empty .big {
    font-size: 1.2rem;
    font-weight: 700;
    margin: 0 0 8px;
  }
  .muted {
    color: var(--muted);
    line-height: 1.5;
  }
  .empty :global(a) {
    color: var(--accent);
  }
  .hist {
    margin: 0 0 0 auto !important;
    padding: 6px 16px !important;
    font-size: 13px;
  }
  .hist:hover,
  .hist:focus-visible {
    box-shadow: 0 0 0 2px var(--accent);
  }
  .go {
    display: inline-block;
    margin: 6px;
    padding: 8px 18px;
    border-radius: 999px;
    color: var(--text) !important;
    background: color-mix(in srgb, var(--text) 14%, transparent);
    text-decoration: none;
    font-weight: 600;
  }
  @media (max-width: 600px) {
    .my {
      padding: 14px 16px 30px;
    }
    .ccard {
      width: 150px;
    }
  }
</style>
