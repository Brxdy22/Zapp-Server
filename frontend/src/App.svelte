<script>
  import { untrack } from 'svelte';
  import SyncDot from './SyncDot.svelte';
  import ProfileSwitch from './ProfileSwitch.svelte';
  import { V, nav } from './vod.svelte.js';
  import { AM } from './watch.svelte.js';
  import { RP } from './reportopen.svelte.js';
  import { S as SY } from './data.svelte.js';
  import { DV, fsHost } from './dvr.svelte.js';
  import { P, exit as exitLive, NEED_PLAYER } from './player.svelte.js';
  import { TV } from './tv.js';
  import { HOLD_HREF } from './holdhref.js';
  import * as SK from './scrollkeep.js';
  import { t, lazy } from './i18n.svelte.js';
  import { O, recheck } from './outage.svelte.js';
  import { parseRoute, guardRoute, bootStack, railOf } from './approute.js';
  import { P as PR, kidOf } from './profiles.svelte.js';
  import { S } from './settings.svelte.js';

  const NAV = [
    { id: 'dashboard', key: 'dashboard', d: 'M4 18a8 8 0 1 1 16 0M12 18l4-5M3 18h18' },
    { id: 'live', key: 'live', d: 'M3 5h18v14H3zM3 10h18M9 10v9M15 10v9' },
    { id: 'movies', key: 'movies', d: 'M4 4h16v16H4zM8 4v16M16 4v16M4 9h4M4 15h4M16 9h4M16 15h4' },
    { id: 'series', key: 'series', d: 'M3 7h18v13H3zM8 3l4 4 4-4' },
    { id: 'myzapp', key: 'myzapp', d: 'M4 6h11M4 12h11M4 18h7M18 13v8M14 17h8' },
    { id: 'recordings', key: 'recordings', d: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6z' },
    { id: 'settings', key: 'settings', d: 'M12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6zM12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9l2.1 2.1M17 17l2.1 2.1M4.9 19.1L7 17M17 7l2.1-2.1' },
  ];

  // Phase 2 TV rail: Home (the dashboard route, TvHome.svelte), Live, Movies, Series, Settings; Recordings only
  // once a recording exists (one cached list read, below). My Zapp / Recordings stay routable.
  const HOME_D = 'M3 11l9-7 9 7M5 10v10h5v-6h4v6h5V10';
  const NAV_TV = TV ? railOf(NAV.map((n) => (n.id === 'dashboard' ? { ...n, key: 'home', d: HOME_D } : n)), { tv: true, recs: true }) : null;

  // Routes: approute.js (pure, tested: tvnav-rail.test.js)
  // Kid profile (kids.py; the server refuses the rest too): Live only, plus Movies / Series / My Zapp when its
  // VOD is on. No Dashboard (TV: Home), no Settings. Read once: a profile switch reloads the page.
  const KID = kidOf();
  // 1.2.0.1: TV kids get TV Home too (rows kid-capped: homerows.js sourcesOf / buildRows + the server's kid rules)
  const KIDPAGES = KID
    ? [...(TV ? ['dashboard'] : []), 'live', ...(KID.mcap ? ['movies'] : []), ...(KID.tcap ? ['series'] : []), ...(KID.mcap || KID.tcap ? ['myzapp', 'vod', 'collection'] : []), 'recordings']
    : null;
  // dev92: pages whose own component has no h1 (Settings lock PIN pad, Live guide, Movies / Series grids)
  const HIDDEN_H1 = { live: 'app.nav.live', movies: 'app.nav.movies', series: 'app.nav.series' };
  // dev100: kids get the Recordings entry only once an adult marked a recording kid OK (one list read, 2 s after
  // start, kid profiles only; the server sends kid OK rows only). Main profile: always.
  let kidRecs = $state(false);
  // Phase 2: the TV (main profile too) asks the same list: once 2 s after start, then again on a DVR change
  // (DV.ver: marks / a recording starting or ending), at most once a minute (ETag: mostly a 304). Kids: once.
  let recT = 0;
  let recAt = 0;
  const recCheck = () => {
    recT = 0;
    recAt = Date.now();
    fetch('/api/dvr/recordings')
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => (kidRecs = !!d?.items?.length))
      .catch(() => {});
  };
  if (KID || TV) {
    $effect(() => {
      if (!KID) void DV.ver;
      untrack(() => {
        if (!recT && !(KID && recAt)) recT = setTimeout(recCheck, recAt ? Math.max(2000, recAt + 60000 - Date.now()) : 2000);
      });
    });
    $effect(() => () => clearTimeout(recT));
  }
  const navShown = $derived(
    NAV_TV
      ? railOf(NAV_TV, { tv: true, kidPages: KIDPAGES, recs: kidRecs })
      : KIDPAGES
        ? NAV.filter((n) => KIDPAGES.includes(n.id) && (n.id !== 'recordings' || kidRecs))
        : NAV,
  );
  const fix = (x) => (x.to && history.replaceState(null, '', x.to), x.r);
  const parse = () => fix(guardRoute(fix(parseRoute(location.hash, TV)), KIDPAGES));
  // Cold start straight into a TV full-screen deep link (#/live/<ch>/full): Home goes under it, so Back from
  // the guide lands on Home, not on a blank page / app exit
  const boot0 = parseRoute(location.hash, TV);
  const bootList = TV && guardRoute(boot0.r, KIDPAGES).to == null ? bootStack(boot0.r, boot0.to, KIDPAGES) : null;
  if (bootList) {
    history.replaceState(null, '', bootList[0]);
    history.pushState(null, '', bootList[1]);
  }
  // dev142: a /full route carries the page under it (from): Back out of that full screen goes there (livefull.js fullBack)
  let route = $state(bootList ? { ...boot0.r, from: bootList[0] } : parse());
  let hash = location.hash;

  // Phase 2: the Live guide and the live player are lazy chunks (first paint of Home / Movies / Settings never
  // parses them). A #/live start fetches both at once. The player mounts on the first Live visit, or on idle
  // after the first paint (a mini player / reminder can start a channel from any page; TV: later, the stick is
  // busy with its first page). The guide renders only once the player's video boxes are attached (its route
  // effect starts the channel at once and that start needs them).
  let guideP = null;
  let playerP = null;
  const loadGuide = () => (guideP ||= lazy(import('./Guide.svelte'), 'guide', 'player').catch((e) => ((guideP = null), Promise.reject(e))));
  let PlayerC = $state(null);
  let plReady = $state(false);
  const loadPlayer = () => (playerP ||= lazy(import('./Player.svelte'), 'player').then((m) => (PlayerC = m.default), () => (playerP = null)));
  const LIVE = /^#\/?live(\/|$|\?)/;
  if (LIVE.test(location.hash)) (loadPlayer(), loadGuide());
  $effect(() => {
    if (route.page === 'live') untrack(() => (loadPlayer(), loadGuide()));
  });
  $effect(() => {
    if (!PlayerC || plReady) return;
    const t = setTimeout(() => (plReady = true)); // after the flush that mounted it (attach effects ran)
    return () => clearTimeout(t);
  });
  $effect(() => {
    let i = 0;
    const idle = () => (window.requestIdleCallback ? (i = requestIdleCallback(() => loadPlayer(), { timeout: 3000 })) : loadPlayer());
    const t = setTimeout(idle, TV ? 6000 : 1500);
    return () => (clearTimeout(t), i && window.cancelIdleCallback?.(i));
  });
  $effect(() => {
    const need = () => loadPlayer();
    addEventListener(NEED_PLAYER, need);
    return () => removeEventListener(NEED_PLAYER, need);
  });

  // "?" opens the keyboard shortcut help (Keys.svelte, own chunk loaded on first use; not while typing)
  let keys = $state(false);
  $effect(() => {
    const on = (e) => {
      if (e.key !== '?' || keys || e.ctrlKey || e.metaKey || e.altKey || e.defaultPrevented) return;
      const t = e.target;
      if (t.isContentEditable || t.closest?.('input, textarea, select')) return;
      e.preventDefault();
      keys = true;
    };
    addEventListener('keydown', on);
    return () => removeEventListener('keydown', on);
  });

  // dev126: subtitle size / background (Settings > Player); defaults: nothing loaded, no style added
  $effect(() => {
    const z = S.subSize;
    const b = S.subBg;
    if (z !== 'm' || !b || document.getElementById('zsub')) import('./substyle.js').then((m) => m.applySub(z, b));
  });

  let mainEl;
  $effect(() => {
    const done = SK.init();
    const on = () => {
      nav.prev = hash;
      const r = parse();
      if (r.full) r.from = hash || '#/dashboard'; // dev142: the page the full screen opened from
      // scroll restore on Back: keep the left page's positions, then put
      // back the ones of the entry we return to once it renders
      const fresh = SK.leave(mainEl, route.page === 'live');
      route = r;
      hash = location.hash;
      SK.enter(mainEl, fresh);
    };
    addEventListener('hashchange', on);
    return () => (removeEventListener('hashchange', on), done());
  });

  // The play route starts (or switches to) its movie; leaving it keeps the
  // movie playing in the mini player
  $effect(() => {
    const r = route;
    if (r.play)
      untrack(() => {
        V.kind = r.kind;
        V.id = r.arg;
      });
  });
  const vodFull = $derived(!!route.play && V.id === route.arg && V.kind === route.kind);
  const isSeries = $derived(route.kind === 'series' || route.kind === 'episode');

  // TV: no pop-out. A player off the Live dock sits in a fixed side spot (top right, tv.css) and the page
  // keeps a right gutter for it; the Dashboard stops playback (live and movie).
  const side = $derived(TV && ((!P.off && !!P.ch && !(P.dockEl && !P.floating)) || (!!V.id && !vodFull)));
  $effect(() => {
    if (TV && route.page === 'dashboard')
      untrack(() => {
        if (P.ch && !P.off) exitLive();
        if (V.id) V.id = null;
      });
  });
  const isOn = (id) =>
    route.page === id ||
    (route.page === 'vod' && route.kind !== 'rec' && (id === 'series' ? isSeries : id === 'movies' && !isSeries)) ||
    (route.page === 'collection' && id === 'movies');

  // Title / channel links everywhere (grids, rows, search, similar, person, My Zapp): one delegated handler.
  // TV long press ('tvhold' from tvnav.js) or a right-click opens the action menu (titleacts.js, lazy).
  // A link with its own menu (Continue watching cards) opens it first: AM.anchor is set, or the right-click
  // was handled (defaultPrevented). Shift + right-click keeps the browser menu.
  function linkActs(e) {
    if (AM.anchor || e.defaultPrevented || e.shiftKey) return;
    const a = e.target.closest?.('a[href]');
    const m = a && HOLD_HREF.exec(a.getAttribute('href'));
    if (!m) return;
    e.preventDefault();
    lazy(import('./titleacts.js'), 'watch', 'title').then((A) => (m[2] ? A.openChannel(a, +m[3]) : A.openTitle(a, m[1], +m[3])));
  }
</script>

{#if O.kind}
  <!-- outage bar: inline (a lazy chunk could not load while the server is down); a full-width bar above the
       rail and page that pushes them down (.app.out), on every page, never over a page header -->
  <div class="outage" role="status" aria-live="polite">
    <span>{t(O.kind === 'server' ? 'app.outage.server' : 'app.outage.upstream')}{#if O.since}<span class="since"> · {t('app.outage.since', { time: new Date(O.since).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) })}</span>{/if}</span>
    <button onclick={recheck}>{t('app.outage.retry')}</button>
  </div>
{/if}
<div class="app" class:out={!!O.kind}>
  <nav aria-label={t('app.nav.aria')}>
    <div class="brand">Zapp</div>
    {#each navShown as n (n.id)}
      <a href={`#/${n.id}`} class:on={isOn(n.id)} class:soon={!['live', 'movies', 'series', 'myzapp', 'recordings', 'dashboard', 'settings'].includes(n.id)}>
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d={n.d} /></svg>
        <span>{t('app.nav.' + n.key)}</span>
        {#if n.id === 'settings' && SY.rep > 0}<b class="nbadge" title={t('app.nav.repBadge', { n: SY.rep })} aria-label={t('app.nav.repBadge', { n: SY.rep })}>{SY.rep > 99 ? '99+' : SY.rep}</b>{/if}
      </a>
    {/each}
    <div class="nfoot"><SyncDot /><ProfileSwitch /></div>
  </nav>
  <main bind:this={mainEl} class:tvside={side}>
    {#if HIDDEN_H1[route.page] || (route.page === 'vod' && (route.kind === 'episode' || route.kind === 'rec'))}
      <!-- dev92 (axe page-has-heading-one): pages without a visible title get a visually hidden h1 -->
      <h1 class="sr-only">{t(HIDDEN_H1[route.page] || (route.kind === 'rec' ? 'app.h1.recording' : 'app.h1.episode'))}</h1>
    {/if}
    {#if route.page === 'live'}
      {#if plReady}
        {#await loadGuide() then G}<G.default channelId={route.arg} full={route.full ? route : null} />{/await}
      {/if}
    {:else if route.page === 'movies' || route.page === 'series'}
      <!-- lazy chunks: the Live tab never loads VOD code -->
      {#key route.page}
        {#await lazy(import('./Movies.svelte'), 'vodfilter', 'watch') then M}<M.default kind={route.page === 'series' ? 'series' : 'movie'} />{/await}
      {/key}
    {:else if route.page === 'vod'}
      {#key route.kind + route.arg}
        {#if route.kind === 'person'}
          {#await lazy(import('./Person.svelte'), 'person', 'title', 'vodfilter') then M}<M.default id={route.arg} />{/await}
        {:else if route.kind !== 'episode' && route.kind !== 'rec'}
          {#await lazy(import('./Title.svelte'), 'title', 'similar', 'coll', 'vodfilter', 'providers', 'watch') then M}<M.default id={route.arg} kind={route.kind} />{/await}
        {/if}
      {/key}
    {:else if route.page === 'collection'}
      {#key route.key + '?' + route.name}
        {#await lazy(import('./Collection.svelte'), 'coll', 'title', 'shelf', 'catalog') then M}<M.default key={route.key} name={route.name} />{/await}
      {/key}
    {:else if route.page === 'myzapp'}
      {#await lazy(import('./MyZapp.svelte'), 'mine', 'catalog', 'shelf', 'title') then M}<M.default row={route.row} />{/await}
    {:else if route.page === 'recordings'}
      {#await lazy(import('./Recordings.svelte'), 'recs') then M}<M.default />{/await}
    {:else if route.page === 'dashboard' && TV}
      <!-- Phase 2: TV Home (rows; own chunk, never the desktop Dashboard) -->
      {#await lazy(import('./TvHome.svelte'), 'tvhome', 'search', 'watch') then M}<M.default />{/await}
    {:else if route.page === 'dashboard'}
      {#await lazy(import('./Dashboard.svelte'), 'dash', 'catalog', 'shelf', 'search', 'profiles', 'watch') then M}<M.default tab={route.tab} svc={route.svc} all={route.all} />{/await}
    {:else if route.page === 'pair'}
      {#await lazy(import('./Devices.svelte'), 'devices', 'profiles') then M}<M.default page code={route.code} />{/await}
    {:else if route.page === 'settings'}
      <!-- Settings lock on: SetGate.svelte asks the PIN first, then shows Settings -->
      {#await lazy(PR.k.slock ? import('./SetGate.svelte') : import('./Settings.svelte'), 'settings', 'tracks', 'login', 'accent', 'pwa', 'reminders', 'profiles', 'providers', 'devices', 'kid') then M}<M.default />{/await}
    {:else}
      <div class="soon-page">
        <h1>{t('app.nav.' + NAV.find((n) => n.id === route.page).key)}</h1>
        <p>{t('app.soon')}</p>
      </div>
    {/if}
  </main>
</div>
{#if PlayerC}<PlayerC />{/if}
{#if keys}
  {#await lazy(import('./Keys.svelte'), 'keys') then M}<M.default onclose={() => (keys = false)} />{/await}
{/if}
<svelte:window ontvhold={linkActs} oncontextmenu={linkActs} />
{#if AM.anchor}
  <!-- action menu of a "more" button (Continue watching / watched marks) -->
  {#await lazy(import('./ActMenu.svelte'), 'watch') then M}{#key AM.n}<M.default />{/key}{/await}
{/if}
{#if RP.ch}
  <!-- dev139: "Report a problem" picker (lazy chunk with report.js, strings 'report'), loaded on the first pick only -->
  {#await lazy(import('./ReportPick.svelte'), 'report') then M}{#key RP.n}<M.default />{/key}{/await}
{/if}
{#if DV.dlg}
  <!-- dev97 DVR consent (schedule conflict / T-90 s slot ask): lazy chunk, one at a time -->
  {#await lazy(import('./DvrDialog.svelte'), 'dvr') then M}{#key DV.dlg.n}<M.default />{/key}{/await}
{/if}
<!-- dev98: the toast host follows a full-screen player stage (fsHost), so Record / Stop always answer visibly -->
<div class="dvrhost" use:fsHost>{#if DV.msg}<div class="dvrmsg" role="status">{t(DV.msg.key, DV.msg.vars)}</div>{/if}</div>
{#if V.id}
  <!-- one title at a time: a new id remounts (old one stops + releases first) -->
  {#await lazy(import('./VodPlayer.svelte'), 'vod', 'providers', 'tracks') then M}
    {#key V.kind + V.id}<M.default id={V.id} kind={V.kind} full={vodFull} />{/key}
  {/await}
{/if}

<style>
  :global(:root) {
    --bg: #0f1114;
    --surface: #181b20;
    --hover: #22262d;
    --border: #2b3038;
    --text: #e8eaed;
    --muted: #9aa0a8;
    --accent: #4cc3ff;
    --accent-soft: rgba(76, 195, 255, 0.14);
    --on-accent: #06202e;
    --panel: #1e2228; /* sticky guide header / channel column */
    --block: #262b32; /* guide program blocks */
    --block-hover: #30363f;
    --divider: #252a31;
    --radius: 12px;
    color-scheme: dark;
  }
  /* light theme (Settings > Layout > Theme): html.light */
  :global(html.light) {
    --bg: #f4f5f7;
    --surface: #ffffff;
    --hover: #eceef2;
    --border: #d9dde3;
    --text: #15181c;
    --muted: #5c636d;
    --accent: #00699e; /* 4.5:1+ on bg, panel, hover, block and block-hover (WCAG AA small text) */
    --accent-soft: rgba(0, 119, 179, 0.12);
    --on-accent: #ffffff;
    --panel: #f0f2f5;
    --block: #e9ecf1;
    --block-hover: #dde2e9;
    --divider: #e3e7ec;
    color-scheme: light;
  }

  :global(body) {
    margin: 0;
    font-family: system-ui, sans-serif;
    font-size: 15px;
    background: var(--bg);
    color: var(--text);
  }
  /* Reduced motion: no animations or smooth scrolling anywhere (components add their own finer rules; .fillbar is the Billboard slide timer, its animationend advances slides) */
  @media (prefers-reduced-motion: reduce) {
    :global(*:not(.fillbar)),
    :global(*::before),
    :global(*::after) {
      animation-duration: 0.01ms !important;
      animation-iteration-count: 1 !important;
      transition-duration: 0.01ms !important;
      scroll-behavior: auto !important;
    }
  }
  /* in the flow, fixed height (.app.out takes it off the page height); z-index: still over full-screen players */
  .dvrhost {
    display: contents;
  }
  .dvrmsg {
    position: fixed;
    left: 50%;
    bottom: calc(24px + env(safe-area-inset-bottom, 0px));
    transform: translateX(-50%);
    z-index: 1001;
    max-width: min(520px, calc(100vw - 32px));
    padding: 8px 16px;
    border-radius: 999px;
    border: 1px solid var(--border);
    background: var(--panel);
    color: var(--text);
    box-shadow: 0 8px 24px rgba(0, 0, 0, 0.35);
    pointer-events: none;
  }
  /* dev101 TV: 10-foot text, above the overscan edge (5 %) */
  :global(html.tv) .dvrmsg {
    bottom: max(24px, 7vh);
    max-width: 70vw;
    padding: 10px 22px;
    font-size: 1.15rem;
  }
  .outage {
    position: relative;
    z-index: 90;
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 12px;
    height: 40px;
    box-sizing: border-box;
    padding: 0 10px 0 14px;
    background: #7a1d1d;
    color: #fff;
    font-size: 0.9rem;
    overflow: hidden;
  }
  .outage > span {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .since {
    opacity: 0.8;
  }
  .app.out {
    height: calc(100vh - 40px);
    height: calc(100dvh - 40px);
  }
  .outage button {
    flex: none;
    border: 0;
    border-radius: 8px;
    padding: 5px 10px;
    font: inherit;
    background: rgba(255, 255, 255, 0.18);
    color: #fff;
    cursor: pointer;
  }
  .outage button:hover {
    background: rgba(255, 255, 255, 0.3);
  }
  /* dev92: shared visually hidden class (screen readers only, no layout): page h1s, labels */
  :global(.sr-only) {
    position: absolute !important;
    width: 1px !important;
    height: 1px !important;
    padding: 0 !important;
    margin: -1px !important;
    overflow: hidden !important;
    clip: rect(0 0 0 0) !important;
    clip-path: inset(50%) !important;
    white-space: nowrap !important;
    border: 0 !important;
  }
  :global(:focus-visible) {
    outline: 2px solid var(--accent);
    outline-offset: 2px;
  }
  .app {
    display: flex;
    height: 100vh;
    height: 100dvh;
  }
  nav {
    flex: none;
    width: 88px;
    display: flex;
    flex-direction: column;
    align-items: stretch;
    gap: 4px;
    padding: 12px 8px;
    box-sizing: border-box;
    background: var(--surface);
    border-right: 1px solid var(--border);
  }
  .nfoot {
    margin-top: auto;
    display: flex;
    flex-direction: column;
    gap: 4px;
  }
  .brand {
    text-align: center;
    font-weight: 700;
    color: var(--accent);
    margin: 4px 0 12px;
  }
  nav a {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 4px;
    padding: 10px 4px;
    font-size: 0.75rem;
    color: var(--muted);
    text-decoration: none;
    border-radius: 10px;
  }
  nav a:hover {
    background: var(--hover);
    color: var(--text);
  }
  nav a.soon {
    opacity: 0.5;
  }
  /* dev139: open report count on Settings (admins; the existing /api/sync poll, no request of its own) */
  nav a {
    position: relative;
  }
  .nbadge {
    position: absolute;
    top: 4px;
    right: 6px;
    min-width: 16px;
    padding: 0 4px;
    border-radius: 8px;
    background: var(--accent);
    color: #fff;
    font-size: 0.65rem;
    line-height: 16px;
    text-align: center;
  }
  nav a.on {
    background: var(--accent-soft);
    color: var(--accent);
    opacity: 1;
  }
  svg {
    width: 22px;
    height: 22px;
    fill: none;
    stroke: currentColor;
    stroke-width: 1.8;
    stroke-linecap: round;
    stroke-linejoin: round;
  }
  main {
    flex: 1;
    min-width: 0;
    padding: 16px;
    box-sizing: border-box;
    overflow: hidden;
  }
  .soon-page {
    color: var(--muted);
  }
  .soon-page h1 {
    color: var(--text);
    margin-top: 0;
  }
  @media (max-width: 700px) {
    .app,
    .app.out {
      flex-direction: column-reverse;
      height: auto;
      min-height: 100dvh;
    }
    nav {
      position: sticky;
      bottom: 0;
      z-index: 20; /* over lifted / positioned poster cards (z 1-5) scrolling under it; players (50+) stay on top */
      width: 100%;
      flex-direction: row;
      justify-content: space-around;
      padding: 4px 4px calc(4px + env(safe-area-inset-bottom, 0px));
      border-right: 0;
      border-top: 1px solid var(--border);
    }
    .brand {
      display: none;
    }
    .nfoot {
      display: contents;
    }
    nav a {
      flex: 1;
      min-width: 0;
      padding: 6px 2px;
      font-size: 0.65rem;
    }
    main {
      overflow: visible;
    }
  }
</style>
