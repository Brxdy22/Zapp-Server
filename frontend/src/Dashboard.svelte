<script>
  // Dashboard page with two tabs: Catalog (default, #/dashboard; lazy DashCatalog chunk with its own poll)
  // and Server (#/dashboard/server; the box system). Server polls /api/stats only while its tab is shown
  // and the page is visible.
  import { Layout } from './boxes.svelte.js';
  import ProfileFilter from './ProfileFilter.svelte';
  import { scopeQ } from './profiles.svelte.js';
  import { CAT_BOXES, CAT_DEFAULTS, SVC_BOXES, SVC_DEFAULTS, cachedServices, loadServices } from './catboxes.js';
  import BoxGrid from './BoxGrid.svelte';
  import LayoutBar from './LayoutBar.svelte';
  import CatSearch from './CatSearch.svelte';

  // svc: Catalog sub tab (#/dashboard/svc/<name>), null = All; all: View all page of its new|pop row
  let { tab = 'catalog', svc = null, all = null } = $props();
  const TABS = [
    { id: 'catalog', label: 'Catalog', href: '#/dashboard' },
    { id: 'server', label: 'Server', href: '#/dashboard/server' },
  ];
  const POLL = 3000;
  let s = $state(null);
  let err = $state('');

  $effect(() => {
    if (tab !== 'server') return;
    const q = scopeQ(); // usage filter: a change restarts the poll at once
    let timer = null;
    let ctl = null;
    let dead = false;
    const tick = async () => {
      timer = null;
      if (dead || document.hidden) return;
      ctl = new AbortController();
      try {
        const r = await fetch('/api/stats' + q, { signal: ctl.signal });
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        s = await r.json();
        err = '';
      } catch (e) {
        if (e.name === 'AbortError') return;
        err = String(e.message || e);
      }
      if (!dead && !document.hidden) timer = setTimeout(tick, POLL);
    };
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
      ctl?.abort();
      document.removeEventListener('visibilitychange', vis);
    };
  });

  const GB = 1024 ** 3;
  const bytes = (n) =>
    n == null ? '–' : n >= GB ? `${(n / GB).toFixed(1)} GB` : `${Math.round(n / 1024 ** 2)} MB`;
  const dur = (sec) => {
    if (sec == null) return '–';
    sec = Math.max(0, Math.round(sec));
    const h = Math.floor(sec / 3600),
      m = Math.floor((sec % 3600) / 60);
    return h ? `${h}h ${m}m` : m ? `${m}m` : `${sec}s`;
  };
  const since = (t) => (s && t ? dur(s.now - t) : '–');
  const ago = (t) => (s && t ? `${dur(s.now - t)} ago` : 'never');
  const pct = (a, b) => (b ? Math.min(100, Math.round((100 * a) / b)) : 0);
  const n = (x) => (x == null ? '–' : x.toLocaleString());
  const href = (p) =>
    p.kind === 'live' ? `#/live/${p.id}` : p.kind === 'movie' ? `#/vod/movie/${p.id}` : null;

  const sys = $derived(s?.system || {});
  const dc = $derived(s?.dispatcharr);
  const usage = $derived(s?.usage);
  // Combined view: Dispatcharr's lists (every app) joined with Zapp's own jobs server-side.
  const st = $derived(s?.streams || { source: 'zapp', live: s?.playing.live || [], vod: s?.playing.vod || [] });
  const nowPlaying = $derived(s ? st.live.length + st.vod.length : 0);
  // Short client label from a user agent: "SomeApp/1.2 (Android ...)" -> "SomeApp"
  const app = (c) => (c.zapp ? 'Zapp' : (c.ua || '').split(/[\s/(]/)[0] || 'client');

  // Box catalogue. The first four are the original panels and the default view; the rest can be added.
  // small: lower default height and narrower flex basis.
  const BOXES = {
    live: { title: 'Live status', desc: 'What plays now plus provider connections' },
    health: { title: 'Server health', desc: 'CPU, RAM, disk, GPU and index state' },
    usage: { title: 'Usage', desc: 'Watch time, top channels and titles, recent plays' },
    catalog: { title: 'Catalog', desc: 'Library counts and TMDB match rates' },
    playing: { title: 'Now playing', desc: 'Live channels and VOD playing in Dispatcharr, Zapp marked' },
    providers: { title: 'Provider connections', desc: 'Used and free slots per provider' },
    cpuram: { title: 'CPU and RAM', desc: 'Host CPU and memory, Zapp share, load', small: true },
    gpu: { title: 'GPU', desc: 'Utilisation, encoder, decoder, memory, temperature', small: true },
    disk: { title: 'Segment disk', desc: 'Space used by the segment tmp folder', small: true },
    index: { title: 'Index and TMDB fill', desc: 'Index build state and TMDB fill progress', small: true },
    library: { title: 'Library', desc: 'Channel, movie and series counts', small: true },
    watch: { title: 'Watch time', desc: 'Hours and plays today, 7 days, all time', small: true },
    topch: { title: 'Top channels', desc: 'Most watched live channels, 30 days' },
    toptitles: { title: 'Top titles', desc: 'Most watched movies and episodes, 30 days' },
    recent: { title: 'Recent plays', desc: 'Last plays longer than 15 s' },
    link: { title: 'Dispatcharr link', desc: 'Reachability, response time, live and VOD load', small: true },
    about: { title: 'Zapp', desc: 'Version, uptime and start time', small: true },
  };
  const PANEL_IDS = ['live', 'health', 'usage', 'catalog'];

  // Layout engine shared with the Catalog tab (boxes.svelte.js). Server keeps its original storage keys
  // (zapp.dashboard.*) and server copy (/api/dashboard/layout); Catalog has its own (zapp.dashcat.*, ?tab=catalog).
  const srv = new Layout({ boxes: BOXES, defaults: PANEL_IDS, prefix: 'zapp.dashboard', tab: 'server' });
  const cat = new Layout({ boxes: CAT_BOXES, defaults: CAT_DEFAULTS, prefix: 'zapp.dashcat', tab: 'catalog' });
  // last known services (localStorage): the sub tab bar on first paint
  let services = $state.raw(cachedServices());
  let svcFetched = false;
  let svcDone = $state(false); // service list request settled (ok or not)
  // one layout per service sub tab, made on first visit (own storage keys + server copy)
  const svcLays = new Map();
  const svcLay = (n) => {
    let l = svcLays.get(n);
    if (!l) svcLays.set(n, (l = new Layout({ boxes: SVC_BOXES, defaults: SVC_DEFAULTS, prefix: `zapp.svclay.${n}`, tab: `svc:${n}` })));
    return l;
  };
  // service list refreshed once per mount, when the Catalog tab is first shown (before the server layout)
  $effect(() => {
    if (tab !== 'catalog' || svcFetched) return;
    svcFetched = true;
    // tiny answer: never aborted (a tab switch keeps it)
    loadServices(
      (list) => (services = list),
      () => (svcDone = true),
    );
  });
  // Catalog sub tabs: All (the box layout) or one service. A service the list does not know falls back
  // to All, but only once the fresh list is in (until then nothing renders: no All chunk/poll for nothing).
  const svcNames = $derived(services.map((x) => x?.name).filter((n) => typeof n === 'string' && n));
  const svcOn = $derived(tab === 'catalog' && svc && svcNames.includes(svc) ? svc : null);
  const svcWait = $derived(tab === 'catalog' && !!svc && !svcOn && !svcDone);
  // layout shown by the header buttons: Server, All, or the service sub tab (not its View all page)
  const lay = $derived(tab === 'server' ? srv : svcOn ? (all ? null : svcLay(svcOn)) : svcWait ? null : cat);
  const svcInfo = $derived(svcOn ? services.find((x) => x?.name === svcOn) : null);
  const subHref = (n) => (n ? `#/dashboard/svc/${encodeURIComponent(n)}` : '#/dashboard');
  // keep the active sub tab in view (narrow widths scroll the bar sideways only); a sub tab switch
  // starts the page at the top
  let subBar = $state(null);
  let dashEl = $state(null);
  let lastSvc;
  $effect(() => {
    const on = svcOn && all ? `${svcOn}\0${all}` : svcOn;
    void svcNames;
    const a = subBar?.querySelector('a.on');
    if (a && (a.offsetLeft < subBar.scrollLeft || a.offsetLeft + a.offsetWidth > subBar.scrollLeft + subBar.clientWidth))
      subBar.scrollLeft = a.offsetLeft - (subBar.clientWidth - a.offsetWidth) / 2;
    if (lastSvc !== undefined && lastSvc !== on && dashEl) dashEl.scrollTop = 0;
    lastSvc = on;
  });
  // server copy fetched once per mount, when its tab is first shown (a service view has no layout)
  $effect(() => {
    const L = lay;
    if (!L || L.fetched) return;
    return L.fetchServer();
  });
</script>

{#snippet meter(label, value, max, text)}
  <div class="meter">
    <div class="ml"><span>{label}</span><span class="mv">{text}</span></div>
    <div class="bar"><div class:hot={pct(value, max) >= 85} style:width={`${pct(value, max)}%`}></div></div>
  </div>
{/snippet}

<div class="dash" bind:this={dashEl}>
  <header>
    <h1>Dashboard</h1>
    <nav class="tabs" aria-label="Dashboard sections">
      {#each TABS as t (t.id)}
        <a href={t.href} class:on={tab === t.id} aria-current={tab === t.id ? 'page' : undefined}>{t.label}</a>
      {/each}
    </nav>
    {#if tab === 'server'}
      {#if s}<span class="sub">Zapp {s.version} · up {dur(s.uptime)}</span>{/if}
      {#if err}<span class="err">Update failed: {err}</span>{/if}
    {/if}
    {#if lay && (tab !== 'server' || s)}<LayoutBar L={lay} />{/if}
  </header>

  {#if tab === 'catalog'}<CatSearch />{/if}

  {#if tab === 'catalog' && svcNames.length}
    <nav class="subtabs" aria-label="Streaming services" bind:this={subBar}>
      <a href={subHref(null)} class:on={!svcOn && !svcWait} aria-current={!svcOn && !svcWait ? 'page' : undefined}>All</a>
      {#each svcNames as n (n)}
        <a href={subHref(n)} class:on={svcOn === n} aria-current={svcOn === n ? 'page' : undefined}>{n}</a>
      {/each}
    </nav>
  {/if}

  {#if tab === 'catalog' && svcWait}
    <!-- unknown service until the fresh list says otherwise -->
  {:else if svcOn}
    {#if all}
      {#await import('./SvcAll.svelte') then M}<M.default name={svcOn} sort={all} />{/await}
    {:else}
      {#await import('./DashSvc.svelte') then M}<M.default L={svcLay(svcOn)} name={svcOn} info={svcInfo} />{/await}
    {/if}
  {:else if tab === 'catalog'}
    {#await import('./DashCatalog.svelte') then M}<M.default L={cat} />{/await}
  {:else}

  {#if !s}
    <p class="muted">{err ? 'Stats unavailable.' : 'Loading…'}</p>
  {:else}
    {#snippet loading()}<p class="muted">Loading…</p>{/snippet}

    {#snippet zbadge()}<span class="tag zapp" title="Played through Zapp">Zapp</span>{/snippet}

    {#snippet clientLine(c)}
      <div class="cl" title={c.ua || ''}>
        {app(c)}{c.ip ? ` · ${c.ip}` : ''}{c.since ? ` · ${since(c.since)}` : ''}
      </div>
    {/snippet}

    {#snippet bPlaying()}
      {#if st.source !== 'dispatcharr' && dc}
        <p class="muted small notice">Dispatcharr not reachable · showing Zapp's own streams only.</p>
      {/if}
      {#if nowPlaying}
        <ul class="list streams">
          {#each st.live as j, i (i)}
            {@const cnt = j.clients?.length || j.viewers || 0}
            <li>
              <div class="row1">
                <span class="tag live">Live</span>
                {#if j.id != null}<a href={`#/live/${j.id}`}>{j.name}</a>{:else}<span>{j.name}</span>{/if}
                {#if j.zapp}{@render zbadge()}{/if}
              </div>
              <div class="row2 meta">
                {since(j.since)} · {cnt} client{cnt === 1 ? '' : 's'}{j.provider ? ` · ${j.provider}` : ''}{j.res
                  ? ` · ${j.res}`
                  : ''}{j.codec ? ` ${j.codec}` : ''}{j.fps ? ` ${Math.round(j.fps)} fps` : ''}{j.kbps
                  ? ` · ${(j.kbps / 1000).toFixed(1)} Mb/s`
                  : ''}{j.zapp && j.viewers != null ? ` · ${j.viewers} in Zapp` : ''}
                {#if j.fail}· <span class="bad">{j.fail}</span>{:else if j.ready === false}· starting{:else if j.idle > 6}· stalled{/if}
              </div>
              {#each j.clients || [] as c, k (k)}{@render clientLine(c)}{/each}
            </li>
          {/each}
          {#each st.vod as j, i (i)}
            <li>
              <div class="row1">
                <span class="tag">{j.kind === 'episode' ? 'Episode' : 'Movie'}</span>
                {#if j.id != null && href(j)}<a href={href(j)}>{j.name}</a>{:else}<span title={j.name}>{j.name}</span>{/if}
                {#if j.zapp}{@render zbadge()}{/if}
              </div>
              <div class="row2 meta">
                {since(j.since)}{j.pos != null ? ` · at ${dur(j.pos)}${j.dur ? ` / ${dur(j.dur)}` : ''}` : ''}{j.provider
                  ? ` · ${j.provider}`
                  : ''}{j.mode ? ` · ${j.mode}${j.enc ? ` (${j.enc})` : ''}` : ''}{j.paused ? ' · buffered ahead' : ''}{j.idle >
                30
                  ? ` · idle ${dur(j.idle)}`
                  : ''}
              </div>
              {#if j.ua || j.ip}{@render clientLine(j)}{/if}
            </li>
          {/each}
        </ul>
      {:else}
        <p class="muted">{st.source === 'dispatcharr' ? 'Nothing playing in Dispatcharr.' : 'Nothing playing in Zapp.'}</p>
      {/if}
    {/snippet}

    {#snippet bProviders()}
      {#if dc?.providers?.length}
        <ul class="list prov">
          {#each dc.providers as p (p.name)}
            <li class:off={!p.active}>
              <span class="pname">{p.name}</span>
              {#if p.limit}
                <span class="slots">
                  {#each Array(Math.max(p.limit, p.used)) as _, i}<i class:used={i < p.used} class:over={i >= p.limit}></i>{/each}
                </span>
                <span class="meta">{p.used} / {p.limit}</span>
              {:else}
                <span class="meta">{p.used} in use</span>
              {/if}
            </li>
          {/each}
        </ul>
        <p class="muted small">
          Dispatcharr: {n(dc.live_channels)} live channel{dc.live_channels === 1 ? '' : 's'} ({n(dc.live_clients)} clients),
          {n(dc.vod_connections)} VOD connection{dc.vod_connections === 1 ? '' : 's'}
        </p>
      {:else}
        <p class="muted">{dc && !dc.ok ? 'Dispatcharr not reachable.' : 'Loading…'}</p>
      {/if}
    {/snippet}

    {#snippet bCpuRam()}
      {#if sys.cpu != null}
        {@render meter('CPU', sys.cpu, 100, `${sys.cpu}%${sys.cpu_zapp != null ? ` · Zapp ${sys.cpu_zapp}%` : ''}`)}
      {/if}
      {#if sys.ram}
        {@render meter('RAM', sys.ram.used, sys.ram.total,
          `${bytes(sys.ram.used)} / ${bytes(sys.ram.total)}${sys.ram_zapp != null ? ` · Zapp ${bytes(sys.ram_zapp)}` : ''}`)}
      {/if}
    {/snippet}

    {#snippet bLoad()}
      {#if sys.load}<p class="muted small">Load {sys.load.join(' · ')} on {sys.cores} cores</p>{/if}
    {/snippet}

    {#snippet bDisk()}
      {#if sys.tmp}
        {@render meter('Segments tmp', sys.tmp.used, sys.tmp.total, `${bytes(sys.tmp.used)} / ${bytes(sys.tmp.total)}`)}
      {:else}
        <p class="muted small">No disk info.</p>
      {/if}
    {/snippet}

    {#snippet bGpu()}
      {#each sys.gpu || [] as g, i (i)}
        {@render meter(`GPU ${g.name}`, g.util, 100,
          `${g.util ?? '–'}% · enc ${g.enc ?? '–'}% · dec ${g.dec ?? '–'}% · ${g.temp ?? '–'}°C`)}
        {@render meter('GPU memory', g.mem_used, g.mem_total, `${n(g.mem_used)} / ${n(g.mem_total)} MiB`)}
      {:else}
        <p class="muted small">No GPU found.</p>
      {/each}
    {/snippet}

    {#snippet bIndex()}
      {#each [['Movies', s.index.movies, s.catalog.movies], ['Series', s.index.series, s.catalog.series]] as [label, ix, c] (label)}
        {#if c && c.tmdb_ids}
          {@render meter(`${label} TMDB fill`, c.filled, c.tmdb_ids,
            `${pct(c.filled, c.tmdb_ids)}% (${n(c.filled)} / ${n(c.tmdb_ids)})${ix.filling ? ` · ${ix.rate || 0}/s` : ''}`)}
        {/if}
        <p class="muted small">
          {label}: {ix.building ? 'building index…' : ix.ready ? `indexed ${ago(ix.built_at)}` : 'not indexed yet'}
        </p>
      {/each}
    {/snippet}

    {#snippet bLibrary()}
      <div class="kpis">
        <div><b>{n(s.catalog.channels)}</b><span>channels</span></div>
        <div><b>{n(s.catalog.movies?.count)}</b><span>movies</span></div>
        <div><b>{n(s.catalog.series?.count)}</b><span>series</span></div>
      </div>
    {/snippet}

    {#snippet bWatch()}
      {#if usage}
        <div class="kpis">
          <div><b>{dur(usage.today.secs)}</b><span>today · {usage.today.plays} plays</span></div>
          <div><b>{dur(usage.week.secs)}</b><span>7 days · {usage.week.plays} plays</span></div>
          <div><b>{dur(usage.all.secs)}</b><span>all time · {usage.all.plays} plays</span></div>
        </div>
      {:else}{@render loading()}{/if}
    {/snippet}

    {#snippet bTopCh()}
      {#if !usage}{@render loading()}
      {:else if usage.top_channels.length}
        <ol class="top">
          {#each usage.top_channels as c (c.id)}
            <li><a href={`#/live/${c.id}`}>{c.name}</a><span class="meta">{dur(c.secs)}</span></li>
          {/each}
        </ol>
      {:else}<p class="muted small">No plays yet.</p>{/if}
    {/snippet}

    {#snippet bTopTitles()}
      {#if !usage}{@render loading()}
      {:else if usage.top_titles.length}
        <ol class="top">
          {#each usage.top_titles as t (t.kind + t.id)}
            <li>
              {#if href(t)}<a href={href(t)}>{t.name}</a>{:else}<span>{t.name}</span>{/if}
              <span class="meta">{dur(t.secs)}</span>
            </li>
          {/each}
        </ol>
      {:else}<p class="muted small">No plays yet.</p>{/if}
    {/snippet}

    {#snippet bRecent()}
      {#if !usage}{@render loading()}
      {:else if usage.recent.length}
        <ul class="list">
          {#each usage.recent as r, i (i)}
            <li>
              <span class="tag" class:live={r.kind === 'live'}>{r.kind === 'live' ? 'Live' : r.kind === 'episode' ? 'Episode' : 'Movie'}</span>
              {#if href(r)}<a href={href(r)}>{r.name}</a>{:else}<span>{r.name}</span>{/if}
              <span class="meta">{ago(r.start)} · {dur(r.secs)}</span>
            </li>
          {/each}
        </ul>
      {:else}<p class="muted small">Plays longer than 15 s show up here.</p>{/if}
    {/snippet}

    {#snippet bLink()}
      {#if dc}
        <p><span class="pill" class:on={dc.ok} class:down={!dc.ok}>{dc.ok ? 'Connected' : 'Not reachable'}</span></p>
        <p class="muted small">
          Checked {ago(dc.checked)}{dc.ms != null ? ` · ${dc.ms} ms` : ''}
        </p>
        {#if dc.ok}
          <p class="muted small">
            {n(dc.live_channels)} live channel{dc.live_channels === 1 ? '' : 's'} · {n(dc.live_clients)} clients ·
            {n(dc.vod_connections)} VOD
          </p>
        {/if}
      {:else}{@render loading()}{/if}
    {/snippet}

    {#snippet bAbout()}
      <div class="kpis two">
        <div><b>{s.version}</b><span>version</span></div>
        <div><b>{dur(s.uptime)}</b><span>uptime</span></div>
      </div>
      <p class="muted small">Started {new Date((s.now - s.uptime) * 1000).toLocaleString()}</p>
    {/snippet}

    {#snippet boxHead(id)}
      {#if id === 'live' || id === 'playing'}<span class="pill" class:on={nowPlaying}>{nowPlaying} playing</span>{/if}
    {/snippet}

    {#snippet boxBody(id)}
            {#if id === 'live'}
              {@render bPlaying()}
              <h3>Provider connections</h3>
              {@render bProviders()}
            {:else if id === 'health'}
              {@render bCpuRam()}
              {#if sys.tmp}{@render bDisk()}{/if}
              {@render bGpu()}
              {@render bLoad()}
              <h3>Index</h3>
              {@render bIndex()}
            {:else if id === 'usage'}
              <ProfileFilter />
              {@render bWatch()}
              {#if usage}
                <div class="cols">
                  <div>
                    <h3>Top channels <span class="muted small">30 days</span></h3>
                    {@render bTopCh()}
                  </div>
                  <div>
                    <h3>Top titles <span class="muted small">30 days</span></h3>
                    {@render bTopTitles()}
                  </div>
                </div>
                <h3>Recent</h3>
                {@render bRecent()}
              {/if}
            {:else if id === 'catalog'}
              {@render bLibrary()}
              {#each [['Movies', s.catalog.movies, s.index.movies], ['Series', s.catalog.series, s.index.series]] as [label, c, ix] (label)}
                {#if c}
                  {@render meter(`${label} with TMDB id`, c.with_tmdb, c.count, `${pct(c.with_tmdb, c.count)}% (${n(c.with_tmdb)})`)}
                  {@render meter(`${label} TMDB details`, c.matched, c.tmdb_ids, `${pct(c.matched, c.tmdb_ids)}% (${n(c.matched)})`)}
                  <p class="muted small">Last index: {ix.built_at ? new Date(ix.built_at * 1000).toLocaleString() : 'never'}</p>
                {/if}
              {/each}
            {:else if id === 'playing'}{@render bPlaying()}
            {:else if id === 'providers'}{@render bProviders()}
            {:else if id === 'cpuram'}{@render bCpuRam()}{@render bLoad()}
            {:else if id === 'gpu'}{@render bGpu()}
            {:else if id === 'disk'}{@render bDisk()}
            {:else if id === 'index'}{@render bIndex()}
            {:else if id === 'library'}{@render bLibrary()}
            {:else if id === 'watch'}{@render bWatch()}
            {:else if id === 'topch'}{@render bTopCh()}
            {:else if id === 'toptitles'}{@render bTopTitles()}
            {:else if id === 'recent'}{@render bRecent()}
            {:else if id === 'link'}{@render bLink()}
            {:else if id === 'about'}{@render bAbout()}{/if}
    {/snippet}

    <BoxGrid L={srv} head={boxHead} body={boxBody} />
  {/if}
  {/if}
</div>

<style>
  .dash {
    height: 100%;
    overflow-y: auto;
    padding: 4px 8px 24px;
    box-sizing: border-box;
  }
  header {
    display: flex;
    flex-wrap: wrap;
    align-items: baseline;
    gap: 6px 14px;
    margin-bottom: 16px;
  }
  h1 {
    margin: 0;
    font-size: 22px;
  }
  .tabs {
    display: flex;
    gap: 2px;
    padding: 2px;
    border-radius: 8px;
    background: var(--hover);
    align-self: center;
  }
  .tabs a {
    padding: 4px 14px;
    border-radius: 6px;
    font-size: 13px;
    font-weight: 600;
    color: var(--muted);
    text-decoration: none;
  }
  .tabs a:hover {
    color: var(--text);
  }
  .tabs a.on {
    background: var(--surface);
    color: var(--text);
    box-shadow: 0 1px 2px rgba(0, 0, 0, 0.2);
  }
  .tabs a:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 1px;
  }
  /* Catalog sub tabs: one per service, scrolls sideways when narrow */
  .subtabs {
    position: relative;
    display: flex;
    gap: 6px;
    overflow-x: auto;
    scrollbar-width: none;
    margin: -6px 0 14px;
    padding: 2px;
  }
  .subtabs::-webkit-scrollbar {
    display: none;
  }
  .subtabs a {
    flex: none;
    padding: 5px 12px;
    border-radius: 999px;
    font-size: 13px;
    font-weight: 600;
    color: var(--muted);
    background: var(--hover);
    text-decoration: none;
    white-space: nowrap;
  }
  .subtabs a:hover {
    color: var(--text);
  }
  .subtabs a.on {
    background: var(--text);
    color: var(--bg, #000);
  }
  .subtabs a:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 1px;
  }
  .sub,
  .muted {
    color: var(--muted);
  }
  .err,
  .bad {
    color: #ff7a7a;
  }
  .small {
    font-size: 13px;
  }
  h3 {
    margin: 18px 0 8px;
    font-size: 13px;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: var(--muted);
  }
  h3 .small {
    text-transform: none;
    letter-spacing: 0;
    font-weight: 400;
  }
  .pill {
    font-size: 12px;
    font-weight: 500;
    padding: 2px 8px;
    border-radius: 99px;
    background: var(--hover);
    color: var(--muted);
  }
  .pill.on {
    background: var(--accent-soft);
    color: var(--accent);
  }
  .pill.down {
    color: #ff7a7a;
  }
  .kpis.two {
    grid-template-columns: repeat(2, 1fr);
  }
  p {
    margin: 6px 0;
  }
  ul,
  ol {
    list-style: none;
    margin: 0;
    padding: 0;
  }
  .list li,
  .top li {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 6px 0;
    border-bottom: 1px solid var(--divider);
    min-width: 0;
  }
  .list li:last-child,
  .top li:last-child {
    border-bottom: 0;
  }
  .list a,
  .list span:not(.tag):not(.meta),
  .top a,
  .top span:not(.meta) {
    flex: 1;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  a {
    color: var(--text);
    text-decoration: none;
  }
  a:hover {
    color: var(--accent);
  }
  .meta {
    color: var(--muted);
    font-size: 13px;
    white-space: nowrap;
    flex: none;
    font-variant-numeric: tabular-nums;
  }
  .tag {
    flex: none;
    font-size: 11px;
    font-weight: 600;
    padding: 2px 6px;
    border-radius: 6px;
    background: var(--hover);
    color: var(--muted);
  }
  .tag.live {
    background: var(--accent-soft);
    color: var(--accent);
  }
  .tag.zapp {
    background: var(--accent);
    color: var(--on-accent);
  }
  .streams li {
    display: block;
  }
  .streams .row1 {
    display: flex;
    align-items: center;
    gap: 8px;
    min-width: 0;
  }
  .streams .row2 {
    display: block;
    white-space: normal;
    margin-top: 2px;
  }
  .streams .cl {
    font-size: 12px;
    color: var(--muted);
    padding-left: 10px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .notice {
    margin-top: 0;
  }
  .prov li.off {
    opacity: 0.5;
  }
  .pname {
    flex: 1;
  }
  .slots {
    display: flex;
    gap: 3px;
    flex: none;
  }
  .slots i {
    width: 10px;
    height: 10px;
    border-radius: 3px;
    background: var(--hover);
    border: 1px solid var(--border);
  }
  .slots i.used {
    background: var(--accent);
    border-color: var(--accent);
  }
  .slots i.over {
    background: #ff7a7a;
    border-color: #ff7a7a;
  }
  .meter {
    margin: 10px 0;
  }
  .ml {
    display: flex;
    justify-content: space-between;
    gap: 10px;
    font-size: 13px;
    margin-bottom: 4px;
  }
  .mv {
    color: var(--muted);
    font-variant-numeric: tabular-nums;
    text-align: right;
  }
  .bar {
    height: 6px;
    border-radius: 3px;
    background: var(--hover);
    overflow: hidden;
  }
  .bar div {
    height: 100%;
    background: var(--accent);
    border-radius: 3px;
    transition: width 0.4s ease;
  }
  .bar div.hot {
    background: #ffb347;
  }
  .kpis {
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 10px;
    margin-bottom: 6px;
  }
  .kpis div {
    background: var(--panel);
    border-radius: 10px;
    padding: 10px 12px;
    display: flex;
    flex-direction: column;
    gap: 2px;
    min-width: 0;
  }
  .kpis b {
    font-size: 20px;
    font-variant-numeric: tabular-nums;
  }
  .kpis span {
    font-size: 12px;
    color: var(--muted);
  }
  .cols {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
    gap: 0 18px;
  }
  @media (max-width: 500px) {
    .dash {
      padding: 0 0 16px;
    }
  }
</style>
