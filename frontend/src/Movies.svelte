<script module>
  // Kept across title page visits: Back lands on the same list/scroll
  const keep = { q: '', items: [], count: 0, more: false, page: 0, top: 0, spike: [], spikeDone: false };
</script>

<script>
  import { seed } from './vod.svelte.js';
  // Movies tab: search, poster grid (paged, loads as you scroll), spike row.
  // Own lazy chunk. Lists are $state.raw (replaced/appended, never mutated deep).
  let q = $state(keep.q);
  let items = $state.raw(keep.items);
  let count = $state(keep.count);
  let more = $state(keep.more);
  let loading = $state(false);
  let error = $state('');
  let spike = $state.raw(keep.spike);
  let spikeDone = $state(keep.spikeDone);
  let sentinel;
  let box;
  let page = keep.page;
  let gen = 0;

  async function load(reset) {
    if (loading && !reset) return;
    const my = reset ? ++gen : gen;
    if (reset) page = 0;
    loading = true;
    error = '';
    try {
      const r = await fetch(`/api/vod/movies?page=${page + 1}${q.trim() ? `&search=${encodeURIComponent(q.trim())}` : ''}`);
      if (!r.ok) throw new Error(r.status);
      const d = await r.json();
      if (my !== gen) return;
      page = d.page;
      count = d.count;
      more = d.more;
      items = reset ? d.items : [...items, ...d.items];
    } catch {
      if (my === gen) error = 'Could not load movies.';
    } finally {
      if (my === gen) loading = false;
    }
  }

  // Search: debounced, first page again
  let t = 0;
  let first = true;
  $effect(() => {
    q;
    if (first) {
      first = false;
      if (!items.length) load(true);
      else box.scrollTop = keep.top;
      return;
    }
    clearTimeout(t);
    t = setTimeout(() => load(true), 250);
    return () => clearTimeout(t);
  });

  // Next page when the sentinel nears the viewport
  $effect(() => {
    const io = new IntersectionObserver((e) => e[0].isIntersecting && more && !loading && load(false), {
      rootMargin: '800px',
    });
    io.observe(sentinel);
    return () => io.disconnect();
  });

  // Spike set: built server-side in the background; poll until done
  $effect(() => {
    let alive = true;
    let tries = 0;
    const get = () =>
      fetch('/api/vod/spike')
        .then((r) => r.json())
        .then((d) => {
          if (!alive) return;
          spike = d.items || [];
          spikeDone = !!d.done;
          if (!d.done && tries++ < 60) setTimeout(get, 10000);
        })
        .catch(() => {});
    get();
    return () => (alive = false);
  });

  // Title page chunk ahead of the first click (tiny, idle time only)
  $effect(() => {
    const id = (window.requestIdleCallback || setTimeout)(() => import('./Title.svelte'), { timeout: 3000 });
    return () => (window.cancelIdleCallback || clearTimeout)(id);
  });

  $effect(() => () => Object.assign(keep, { q, items, count, more, page, top: box?.scrollTop ?? 0, spike, spikeDone }));

  const codecs = (i) => (i ? `${i.ext || '?'} · ${i.video?.codec ?? '?'}/${i.audio?.codec ?? '-'} → ${i.auto}` : '');
</script>

<div class="vod" bind:this={box}>
  <header>
    <input type="search" placeholder="Search movies" bind:value={q} aria-label="Search movies" />
    <span class="count">{count ? `${count.toLocaleString()} movies` : ''}</span>
  </header>

  {#if !q.trim() && (spike.length || !spikeDone)}
    <h2>Spike test set {spikeDone ? '' : '(probing…)'}</h2>
    <div class="row">
      {#each spike as m (m.id)}
        <a class="card" href={`#/vod/movie/${m.id}`} title={m.name} onclick={() => seed.set(m.id, m)}>
          <div class="poster">
            {#if m.poster}<img src={`/api/vod/poster/${m.poster}`} alt="" loading="lazy" decoding="async" />{/if}
          </div>
          <div class="name">{m.name}</div>
          <div class="meta tag">{codecs(m.info)}</div>
        </a>
      {/each}
    </div>
  {/if}

  <div class="grid">
    {#each items as m (m.id)}
      <a class="card" href={`#/vod/movie/${m.id}`} title={m.name} onclick={() => seed.set(m.id, m)}>
        <div class="poster">
          {#if m.poster}<img src={`/api/vod/poster/${m.poster}`} alt="" loading="lazy" decoding="async" />{/if}
        </div>
        <div class="name">{m.name}</div>
        <div class="meta">{m.year ?? ''}{m.rating ? ` · ★ ${m.rating}` : ''}</div>
      </a>
    {/each}
  </div>
  {#if error}<p class="msg">{error}</p>{/if}
  {#if loading}<p class="msg">Loading…</p>{/if}
  {#if !loading && !items.length && !error}<p class="msg">No movies.</p>{/if}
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
    align-items: center;
    gap: 12px;
    margin-bottom: 12px;
  }
  input {
    flex: 1;
    max-width: 420px;
    padding: 8px 12px;
    border-radius: 10px;
    border: 1px solid var(--border);
    background: var(--surface);
    color: var(--text);
    font: inherit;
  }
  .count,
  .msg {
    color: var(--muted);
    font-size: 0.85rem;
  }
  h2 {
    font-size: 1rem;
    margin: 4px 0 8px;
  }
  .row {
    display: grid;
    grid-auto-flow: column;
    grid-auto-columns: 132px;
    gap: 12px;
    overflow-x: auto;
    padding-bottom: 8px;
    margin-bottom: 16px;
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
  }
  .poster {
    aspect-ratio: 2 / 3;
    border-radius: 8px;
    overflow: hidden;
    background: var(--block);
  }
  .poster img {
    width: 100%;
    height: 100%;
    object-fit: cover;
    display: block;
  }
  .card:hover .poster,
  .card:focus-visible .poster {
    outline: 2px solid var(--accent);
  }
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
  .tag {
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .sentinel {
    height: 1px;
  }
</style>
