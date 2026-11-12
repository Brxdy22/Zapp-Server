<script module>
  // Per kind (movie | series). keep: kept across title page visits, Back lands
  // on the same list/scroll; genres/cats: last lists, instant render next visit
  const KINDS = {
    movie: { api: '/api/vod/movies', q: '', hash: '#/movies', ss: 'zapp.movies', noun: 'movies', page: 'movie' },
    series: { api: '/api/vod/series', q: '?kind=series', hash: '#/series', ss: 'zapp.series', noun: 'series', page: 'series' },
  };
  for (const k of Object.values(KINDS)) {
    k.keep = { key: null, items: [], count: 0, more: false, page: 0, idx: true };
    k.genres = null;
    k.cats = null;
  }
  const DEF = { sort: 'year', q: '', c: '', yf: '', yt: '', r: '', g: [], gm: 'all', t: false };
</script>

<script>
  import { untrack } from 'svelte';
  import { seed, PL, loadPlayed } from './vod.svelte.js';
  import { lift } from './lift.js';
  // Movies and Series tabs (kind): search, sort + filter bar, poster grid
  // (paged, loads as you scroll). Filters live in the hash (#/movies?sort=..,
  // #/series?..) so Back keeps them, and in sessionStorage so the tab link
  // restores them too. Own lazy chunk. Lists are $state.raw (replaced/appended,
  // never mutated deep). App remounts this per kind.
  let { kind = 'movie' } = $props();
  // svelte-ignore state_referenced_locally
  const K = KINDS[kind] || KINDS.movie;
  const keep = K.keep;
  // played marks on movie cards (Zapp + AerioTV progress): one small request per visit
  const movies = K.page === 'movie';
  if (movies) loadPlayed();
  const SS = K.ss;
  const SORTS = [
    ['year', 'Year: newest'],
    ['year_asc', 'Year: oldest'],
    ['name', 'Name A-Z'],
    ['rating', 'Rating: high'],
    ['rating_asc', 'Rating: low'],
    ['added', 'Recently added'],
    ['popular', 'Popular'],
  ];

  function fromHash() {
    const i = location.hash.indexOf('?');
    if (i < 0) {
      try {
        const s = JSON.parse(sessionStorage.getItem(SS) || 'null');
        if (s) return { ...DEF, ...s };
      } catch {}
      return { ...DEF };
    }
    const p = new URLSearchParams(location.hash.slice(i + 1));
    return {
      sort: p.get('sort') || DEF.sort,
      q: p.get('q') || '',
      c: p.get('c') || '',
      yf: p.get('yf') || '',
      yt: p.get('yt') || '',
      r: p.get('r') || '',
      g: (p.get('g') || '').split(',').filter(Boolean),
      gm: p.get('gm') === 'any' ? 'any' : 'all',
      t: p.get('t') === '1',
    };
  }

  const f = $state(fromHash());
  let items = $state.raw([]);
  let count = $state(0);
  let more = $state(false);
  let loading = $state(false);
  let error = $state('');
  let idx = $state(true); // false: index still building, Dispatcharr fallback (search only)
  let genres = $state.raw(K.genres || []);
  let cats = $state.raw(K.cats || []);
  let catRow;
  let instant = false; // a category tap reloads at once (no typing debounce)
  let fill = $state(null);
  let open = $state(false); // filter panel on phones
  let gOpen = $state(false); // genre popover
  let sentinel;
  let box;
  let page = 0;
  let gen = 0;

  const yr = (v) => (/^\d{4}$/.test(String(v).trim()) ? String(v).trim() : '');
  // API query (without page) and the hash query, both from the filter state
  function api() {
    const p = new URLSearchParams();
    if (f.sort !== 'year') p.set('sort', f.sort);
    if (f.q.trim()) p.set('q', f.q.trim());
    if (f.c) p.set('category', f.c);
    if (yr(f.yf)) p.set('year_from', yr(f.yf));
    if (yr(f.yt)) p.set('year_to', yr(f.yt));
    if (f.r) p.set('min_rating', f.r);
    if (f.g.length) p.set('genre', f.g.join(','));
    if (f.g.length > 1 && f.gm === 'any') p.set('gmode', 'any');
    if (f.t) p.set('tmdb', '1');
    return p.toString();
  }
  function hashQ() {
    const p = new URLSearchParams();
    if (f.sort !== DEF.sort) p.set('sort', f.sort);
    if (f.q.trim()) p.set('q', f.q.trim());
    if (f.c) p.set('c', f.c);
    if (yr(f.yf)) p.set('yf', yr(f.yf));
    if (yr(f.yt)) p.set('yt', yr(f.yt));
    if (f.r) p.set('r', f.r);
    if (f.g.length) p.set('g', f.g.join(','));
    if (f.gm === 'any') p.set('gm', 'any');
    if (f.t) p.set('t', '1');
    return p.toString();
  }
  const key = $derived(api());
  const active = $derived(
    (yr(f.yf) ? 1 : 0) + (yr(f.yt) ? 1 : 0) + (f.r ? 1 : 0) + f.g.length + (f.t ? 1 : 0),
  );

  async function load(reset) {
    const k = key;
    // next page only of the list on screen: mid-typing the key is already the new
    // query (its reset is still debounced), its page 2 must not land on the old list
    if (!reset && (loading || k !== keep.key)) return;
    const my = reset ? ++gen : gen;
    if (reset) page = 0;
    loading = true;
    error = '';
    try {
      const r = await fetch(`${K.api}?page=${page + 1}${k ? '&' + k : ''}`);
      if (!r.ok) throw new Error(r.status);
      const d = await r.json();
      if (my !== gen) return;
      page = d.page;
      count = d.count;
      more = d.more;
      idx = !!d.index;
      items = reset ? d.items : [...items, ...d.items];
      keep.key = k;
    } catch {
      if (my === gen) error = `Could not load ${K.noun}.`;
    } finally {
      if (my === gen) loading = false;
    }
  }

  // Filter change: hash + session updated, first page again (debounced for typing)
  let t = 0;
  let first = true;
  $effect(() => {
    const k = key;
    const h = hashQ();
    const want = `${K.hash}${h ? '?' + h : ''}`;
    if (location.hash !== want) history.replaceState(history.state, '', want);
    const js = JSON.stringify(f);
    return untrack(() => {
      try {
        sessionStorage.setItem(SS, js);
      } catch {}
      if (first) {
        first = false;
        // scroll depth on Back: App's scrollkeep (needs these kept items to be tall enough)
        if (keep.key === k && keep.items.length) ({ items, count, more, page, idx } = keep);
        else load(true);
        return;
      }
      clearTimeout(t);
      t = setTimeout(
        () => {
          box.scrollTop = 0;
          load(true);
        },
        instant ? 0 : 220,
      );
      instant = false;
      return () => clearTimeout(t);
    });
  });

  // Next page when the sentinel nears the viewport
  $effect(() => {
    const io = new IntersectionObserver((e) => e[0].isIntersecting && more && !loading && load(false), {
      rootMargin: '800px',
    });
    io.observe(sentinel);
    return () => io.disconnect();
  });

  // Genres (once per session) + TMDB fill progress (polled only while filling)
  $effect(() => {
    let alive = true;
    let tid = 0;
    fetch('/api/vod/genres' + K.q) // ETag: usually a 304
      .then((r) => r.json())
      .then((d) => alive && (genres = K.genres = d.genres || []))
      .catch(() => {});
    fetch('/api/vod/categories' + K.q)
      .then((r) => r.json())
      .then((d) => {
        if (!alive) return;
        cats = K.cats = d.categories || [];
        // deep link / Back: the picked chip in view. Sideways only: scrollIntoView would also
        // scroll the page (.vod) up to the chip and undo the Back scroll restore
        queueMicrotask(() => {
          const on = catRow?.querySelector('.on');
          if (!on) return;
          const r = on.getBoundingClientRect(),
            c = catRow.getBoundingClientRect();
          if (r.left < c.left || r.right > c.right) catRow.scrollLeft += r.left - c.left - (c.width - r.width) / 2;
        });
      })
      .catch(() => {});
    const poll = () =>
      fetch('/api/vod/fill' + K.q)
        .then((r) => r.json())
        .then((d) => {
          if (!alive) return;
          fill = d;
          if (d.on && d.pct < 100) tid = setTimeout(poll, 20000);
          if (d.ready && !idx) load(true); // index finished: sort + filters now work
        })
        .catch(() => {});
    poll();
    return () => {
      alive = false;
      clearTimeout(tid);
    };
  });

  // Title page chunk ahead of the first click (tiny, idle time only)
  $effect(() => {
    const id = (window.requestIdleCallback || setTimeout)(() => import('./Title.svelte'), { timeout: 3000 });
    return () => (window.cancelIdleCallback || clearTimeout)(id);
  });

  $effect(() => () => Object.assign(keep, { items, count, more, page, idx }));

  function toggleGenre(name) {
    f.g = f.g.includes(name) ? f.g.filter((x) => x !== name) : [...f.g, name];
  }
  function reset() {
    Object.assign(f, { ...DEF, q: f.q, sort: f.sort, c: f.c });
  }
  function pick(c) {
    if (f.c === c) return;
    instant = true;
    f.c = c;
  }
  const filling = $derived(fill && fill.on && fill.pct < 100 ? `TMDB data filling ${Math.floor(fill.pct)}%` : '');
</script>

<svelte:window onclick={(e) => gOpen && !e.target.closest?.('.genres') && (gOpen = false)} />

<div class="vod" bind:this={box}>
  <header>
    <div class="top">
      <input type="search" placeholder={`Search ${K.noun}`} bind:value={f.q} aria-label={`Search ${K.noun}`} />
      <select bind:value={f.sort} aria-label="Sort" disabled={!idx}>
        {#each SORTS as [v, l] (v)}<option value={v}>{l}</option>{/each}
      </select>
      <button class="ftoggle" class:on={active} onclick={() => (open = !open)} aria-expanded={open}>
        Filters{active ? ` (${active})` : ''}
      </button>
    </div>
    <div class="filters" class:open>
      <label class="years">
        <span>Year</span>
        <input type="number" inputmode="numeric" min="1900" max="2100" placeholder="from" bind:value={f.yf} disabled={!idx} />
        <span>–</span>
        <input type="number" inputmode="numeric" min="1900" max="2100" placeholder="to" bind:value={f.yt} disabled={!idx} />
      </label>
      <select bind:value={f.r} aria-label="Minimum rating" disabled={!idx}>
        <option value="">Any rating</option>
        {#each [5, 6, 7, 7.5, 8] as n (n)}<option value={String(n)}>★ {n}+</option>{/each}
      </select>
      <details class="genres" bind:open={gOpen}>
        <summary class:on={f.g.length}>Genres{f.g.length ? ` (${f.g.length})` : ''}</summary>
        <div class="pop">
          {#if f.g.length > 1}
            <div class="gm">
              <button class:on={f.gm === 'all'} onclick={() => (f.gm = 'all')}>Match all</button>
              <button class:on={f.gm === 'any'} onclick={() => (f.gm = 'any')}>Match any</button>
            </div>
          {/if}
          <div class="chips">
            {#each genres as g (g.name)}
              <button class="chip" class:on={f.g.includes(g.name)} onclick={() => toggleGenre(g.name)}>{g.name}</button>
            {:else}
              <span class="muted">No genres yet.</span>
            {/each}
          </div>
        </div>
      </details>
      <label class="check"><input type="checkbox" bind:checked={f.t} disabled={!idx} /> Has TMDB</label>
      {#if active}<button class="link" onclick={reset}>Reset</button>{/if}
    </div>
    {#if cats.length && idx}
      <div class="cats" bind:this={catRow} role="toolbar" aria-label="Categories">
        <button class="chip" class:on={!f.c} onclick={() => pick('')}>All</button>
        {#each cats as c (c.name)}
          <button class="chip" class:on={f.c === c.name} onclick={() => pick(c.name)}
            >{c.name}<small>{c.count.toLocaleString()}</small></button
          >
        {/each}
      </div>
    {/if}
    <div class="count">
      {count ? `${count.toLocaleString()} ${K.noun}` : ''}
      {#if !idx}<span> · building index, sort and filters soon</span>{/if}
      {#if filling}<span title="Genres and popularity come in slowly in the background"> · {filling}</span>{/if}
    </div>
  </header>

  <div class="grid" use:lift>
    {#each items as m (m.id)}
      {@const pm = movies ? PL.d.m[m.id] : null}
      <a class="card lift" href={`#/vod/${K.page}/${m.id}`} title={m.name} onclick={() => seed.set(`${K.page}:${m.id}`, m)}>
        <div class="poster lift-art">
          {#if m.poster}<img src={`/api/vod/poster/${m.poster}`} alt="" loading="lazy" decoding="async" />{/if}
          {#if pm}{#if pm[0] >= 1}<span class="pl" title="Watched">✓</span>{:else}<span class="bar"><i style:width={`${pm[0] * 100}%`}></i></span>{/if}{/if}
        </div>
        <div class="name">{m.name}</div>
        <div class="meta">{m.year ?? ''}{m.rating ? ` · ★ ${m.rating}` : ''}</div>
      </a>
    {/each}
  </div>
  {#if error}<p class="msg">{error}</p>{/if}
  {#if loading}<p class="msg">Loading…</p>{/if}
  {#if !loading && !items.length && !error}<p class="msg">No {K.noun}.</p>{/if}
  <div bind:this={sentinel} class="sentinel"></div>
</div>

<style>
  .vod {
    height: 100%;
    overflow-y: auto;
    overscroll-behavior: contain;
  }
  header {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px 10px;
    margin-bottom: 12px;
  }
  .top,
  .filters {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px;
  }
  .top {
    flex: 1 1 360px;
    max-width: 640px;
  }
  .top input {
    flex: 1;
    min-width: 0;
  }
  input,
  select,
  summary,
  .ftoggle {
    padding: 7px 10px;
    border-radius: 10px;
    border: 1px solid var(--border);
    background: var(--surface);
    color: var(--text);
    font: inherit;
    font-size: 0.85rem;
  }
  input:disabled,
  select:disabled {
    opacity: 0.5;
  }
  .years {
    display: flex;
    align-items: center;
    gap: 4px;
    font-size: 0.85rem;
    color: var(--muted);
  }
  .years input {
    width: 4.6em;
    padding-inline: 8px;
    -moz-appearance: textfield;
    appearance: textfield;
  }
  .years input::-webkit-inner-spin-button,
  .years input::-webkit-outer-spin-button {
    -webkit-appearance: none;
    margin: 0;
  }
  .ftoggle {
    display: none;
    cursor: pointer;
  }
  .ftoggle.on,
  summary.on {
    border-color: var(--accent);
    color: var(--accent);
  }
  .genres {
    position: relative;
  }
  summary {
    list-style: none;
    cursor: pointer;
    user-select: none;
  }
  summary::-webkit-details-marker {
    display: none;
  }
  .pop {
    position: absolute;
    z-index: 5;
    top: calc(100% + 6px);
    left: 0;
    width: min(420px, 80vw);
    max-height: 50vh;
    overflow-y: auto;
    padding: 10px;
    border-radius: var(--radius);
    border: 1px solid var(--border);
    background: var(--surface);
    box-shadow: 0 8px 28px rgba(0, 0, 0, 0.35);
  }
  .chips {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
  }
  .chip,
  .gm button {
    padding: 4px 10px;
    border-radius: 999px;
    border: 1px solid var(--border);
    background: transparent;
    color: var(--text);
    font: inherit;
    font-size: 0.8rem;
    cursor: pointer;
  }
  .chip.on,
  .gm button.on {
    background: var(--accent-soft);
    border-color: var(--accent);
    color: var(--accent);
  }
  .gm {
    display: flex;
    gap: 6px;
    margin-bottom: 8px;
  }
  .check {
    display: flex;
    align-items: center;
    gap: 6px;
    font-size: 0.85rem;
    color: var(--muted);
    cursor: pointer;
  }
  .check input {
    accent-color: var(--accent);
  }
  .link {
    background: none;
    border: none;
    color: var(--accent);
    font: inherit;
    font-size: 0.85rem;
    cursor: pointer;
    padding: 4px;
  }
  .count,
  .msg,
  .muted {
    color: var(--muted);
    font-size: 0.8rem;
  }
  .count {
    flex-basis: 100%;
  }
  .cats {
    flex-basis: 100%;
    min-width: 0;
    display: flex;
    gap: 6px;
    overflow-x: auto;
    overscroll-behavior-x: contain;
    scrollbar-width: none;
    -webkit-overflow-scrolling: touch;
    padding-bottom: 2px;
  }
  .cats::-webkit-scrollbar {
    display: none;
  }
  .cats .chip {
    flex: none;
    white-space: nowrap;
    padding: 5px 12px;
  }
  .cats small {
    margin-left: 6px;
    font-size: 0.7rem;
    opacity: 0.65;
  }
  .grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(132px, 1fr));
    gap: 16px 12px;
  }
  .card {
    color: var(--text);
    text-decoration: none;
    min-width: 0;
    content-visibility: auto;
    contain-intrinsic-size: 132px 240px;
    overflow-clip-margin: 14px; /* paint containment would cut the lifted poster at the card edge */
  }
  .poster {
    position: relative;
    aspect-ratio: 2 / 3;
    border-radius: 8px;
    overflow: hidden;
    background: var(--block);
  }
  .pl {
    position: absolute;
    top: 6px;
    right: 6px;
    width: 20px;
    height: 20px;
    border-radius: 50%;
    background: var(--accent);
    color: #fff;
    font-size: 12px;
    line-height: 20px;
    text-align: center;
    box-shadow: 0 1px 3px #0008;
  }
  .bar {
    position: absolute;
    left: 0;
    right: 0;
    bottom: 0;
    height: 3px;
    background: #0009;
  }
  .bar i {
    display: block;
    height: 100%;
    background: var(--accent);
  }
  .poster img {
    width: 100%;
    height: 100%;
    object-fit: cover;
    display: block;
  }
  /* hover / focus: shared lift (lift.css) */
  .name {
    font-size: 0.82rem;
    margin-top: 6px;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .meta {
    font-size: 0.72rem;
    color: var(--muted);
  }
  .sentinel {
    height: 1px;
  }
  @media (max-width: 700px) {
    .top {
      flex-basis: 100%;
    }
    .ftoggle {
      display: block;
    }
    .filters {
      display: none;
    }
    .filters.open {
      display: flex;
    }
    .grid {
      grid-template-columns: repeat(auto-fill, minmax(104px, 1fr));
      gap: 12px 8px;
    }
  }
</style>
