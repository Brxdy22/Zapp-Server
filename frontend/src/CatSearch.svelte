<script>
  // Catalog tab search box: live channels, movies and series in one type-ahead (GET /api/search?q=).
  // Nothing runs until the user types; 200 ms debounce, a newer query aborts the older request, the
  // panel holds at most 8 rows per group (+ "See all" links). Arrows move, Enter opens, Esc closes,
  // a click outside closes.
  const MIN = 2;
  const WAIT = 200;

  let q = $state('');
  let res = $state.raw(null); // last answer for `shown`
  let shown = $state(''); // query the answer belongs to
  let busy = $state(false);
  let open = $state(false);
  let act = $state(-1); // keyboard row (index into rows), -1 = none
  let root = $state(null);
  let input = $state(null);
  let panel = $state(null);
  let timer = null;
  let ctl = null;

  const enc = (s) => encodeURIComponent(s);
  // flat list of navigable rows (render order): channels, movies (+ see all), series (+ see all)
  const rows = $derived.by(() => {
    if (!res) return [];
    const out = [];
    for (const c of res.channels.items) out.push({ t: 'ch', key: `c${c.id}`, href: `#/live/${c.id}`, c });
    for (const g of ['movies', 'series']) {
      const kind = g === 'movies' ? 'movie' : 'series';
      for (const c of res[g].items) out.push({ t: g, key: `${g}${c.id}`, href: `#/vod/${kind}/${c.id}`, c });
      if (res[g].total > res[g].items.length)
        out.push({ t: g, all: true, key: `${g}-all`, href: `#/${g}?q=${enc(res.q)}`, n: res[g].total });
    }
    return out;
  });
  const total = $derived(res ? res.channels.total + res.movies.total + res.series.total : 0);
  const idx = $derived(new Map(rows.map((r, i) => [r.key, i])));

  function stop() {
    clearTimeout(timer);
    timer = null;
    ctl?.abort();
    ctl = null;
  }
  async function run(text) {
    timer = null;
    ctl?.abort();
    const c = (ctl = new AbortController());
    busy = true;
    try {
      const r = await fetch(`/api/search?q=${enc(text)}`, { signal: c.signal });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const d = await r.json();
      if (c !== ctl) return;
      res = d;
      shown = text;
      act = -1;
    } catch (e) {
      if (e.name === 'AbortError' || c !== ctl) return;
      res = null;
      shown = text;
    } finally {
      if (c === ctl) {
        busy = false;
        ctl = null;
      }
    }
  }
  function oninput() {
    const text = q.trim().replace(/\s+/g, ' ');
    stop();
    if (text.length < MIN) {
      busy = false;
      res = null;
      shown = '';
      open = false;
      return;
    }
    open = true;
    if (text === shown && res) return (busy = false);
    busy = true;
    timer = setTimeout(() => run(text), WAIT);
  }
  function close() {
    open = false;
    act = -1;
  }
  function go(r) {
    if (!r) return;
    close();
    input?.blur();
    location.hash = r.href;
  }
  function onkeydown(e) {
    if (e.key === 'Escape') {
      if (open) {
        e.preventDefault();
        close();
      } else if (q) {
        e.preventDefault();
        q = '';
        oninput();
      }
      return;
    }
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      if (!rows.length) return;
      e.preventDefault();
      if (!open) {
        open = q.trim().length >= MIN;
        return;
      }
      const n = rows.length;
      act = e.key === 'ArrowDown' ? (act + 1) % n : act <= 0 ? n - 1 : act - 1;
      return;
    }
    if (e.key === 'Enter' && !e.isComposing && open && rows.length) {
      e.preventDefault();
      go(rows[act >= 0 ? act : 0]);
    }
  }
  function onfocus() {
    if (q.trim().length >= MIN && (res || busy)) open = true;
  }
  // click outside closes: listener only while the panel is open
  $effect(() => {
    if (!open) return;
    const down = (e) => {
      if (root && !root.contains(e.target)) close();
    };
    document.addEventListener('pointerdown', down, true);
    return () => document.removeEventListener('pointerdown', down, true);
  });
  // keyboard row stays in view
  $effect(() => {
    if (act < 0 || !panel) return;
    panel.querySelector(`[data-i="${act}"]`)?.scrollIntoView({ block: 'nearest' });
  });
  $effect(() => stop);
  const hide = (e) => (e.currentTarget.style.visibility = 'hidden');
  const optId = (i) => `cs-opt-${i}`;
</script>

{#snippet item(r)}
  {@const i = idx.get(r.key)}
  <a
    href={r.href}
    id={optId(i)}
    data-i={i}
    role="option"
    aria-selected={act === i}
    class:act={act === i}
    class:all={r.all}
    tabindex="-1"
    onclick={(e) => {
      e.preventDefault();
      go(r);
    }}
  >
    {#if r.all}
      See all {r.n.toLocaleString()} {r.t}
    {:else if r.t === 'ch'}
      <span class="logo">{#if r.c.logo}<img src={r.c.logo} alt="" loading="lazy" decoding="async" onerror={hide} />{/if}</span>
      {#if r.c.number}<span class="num">{r.c.number}</span>{/if}
      <span class="name">{r.c.name}</span>
    {:else}
      <span class="poster">{#if r.c.poster}<img src={r.c.poster} alt="" loading="lazy" decoding="async" onerror={hide} />{/if}</span>
      <span class="name">{r.c.name}</span>
      {#if r.c.year}<span class="year">{r.c.year}</span>{/if}
    {/if}
  </a>
{/snippet}

{#snippet group(label, g, list)}
  {#if g.total}
    <div class="grp" role="group" aria-label={label}>
      <div class="gh">{label} <span>{g.total.toLocaleString()}</span></div>
      {#each list as r (r.key)}{@render item(r)}{/each}
    </div>
  {/if}
{/snippet}

<div class="cs" bind:this={root}>
  <svg class="ico" viewBox="0 0 24 24" aria-hidden="true"
    ><path d="M10 4a6 6 0 1 0 3.9 10.6l4.7 4.7 1.4-1.4-4.7-4.7A6 6 0 0 0 10 4zm0 2a4 4 0 1 1 0 8 4 4 0 0 1 0-8z" /></svg
  >
  <input
    type="search"
    bind:this={input}
    bind:value={q}
    {oninput}
    {onkeydown}
    {onfocus}
    placeholder="Search channels, movies and series"
    aria-label="Search channels, movies and series"
    role="combobox"
    aria-autocomplete="list"
    aria-expanded={open}
    aria-controls="cs-panel"
    aria-activedescendant={open && act >= 0 ? optId(act) : undefined}
    autocomplete="off"
    spellcheck="false"
  />
  {#if open}
    <div class="panel" id="cs-panel" role="listbox" aria-label="Search results" bind:this={panel}>
      {#if res && shown}
        {#if total}
          {@render group('Channels', res.channels, rows.filter((r) => r.t === 'ch'))}
          {@render group('Movies', res.movies, rows.filter((r) => r.t === 'movies'))}
          {@render group('Series', res.series, rows.filter((r) => r.t === 'series'))}
        {:else}
          <p class="msg">No matches for “{shown}”.</p>
        {/if}
        {#if res.ready === false}<p class="msg small">Library index still building: movies and series may be missing.</p>{/if}
      {:else if busy}
        <p class="msg">Searching…</p>
      {:else}
        <p class="msg">Search failed.</p>
      {/if}
    </div>
  {/if}
</div>

<style>
  .cs {
    position: relative;
    max-width: 560px;
    margin: -6px 0 12px;
  }
  .ico {
    position: absolute;
    left: 11px;
    top: 50%;
    width: 16px;
    height: 16px;
    transform: translateY(-50%);
    fill: var(--muted);
    pointer-events: none;
  }
  input {
    width: 100%;
    box-sizing: border-box;
    padding: 8px 12px 8px 34px;
    border: 1px solid var(--border);
    border-radius: 999px;
    background: var(--surface);
    color: var(--text);
    font: inherit;
    font-size: 14px;
  }
  input:focus {
    outline: none;
    border-color: var(--accent);
  }
  .panel {
    position: absolute;
    z-index: 30;
    left: 0;
    right: 0;
    top: calc(100% + 6px);
    max-height: min(70vh, 640px);
    overflow-y: auto;
    padding: 6px;
    border: 1px solid var(--border);
    border-radius: var(--radius, 12px);
    background: var(--surface);
    box-shadow: 0 12px 32px rgba(0, 0, 0, 0.35);
    contain: content;
  }
  .grp + .grp {
    margin-top: 6px;
    padding-top: 6px;
    border-top: 1px solid var(--divider, var(--border));
  }
  .gh {
    padding: 4px 8px;
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 0.04em;
    text-transform: uppercase;
    color: var(--muted);
  }
  .gh span {
    font-weight: 600;
    margin-left: 4px;
  }
  a {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 5px 8px;
    border-radius: 8px;
    color: var(--text);
    text-decoration: none;
    font-size: 14px;
    min-height: 32px;
  }
  a:hover,
  a.act {
    background: var(--hover);
  }
  a.act {
    outline: 1px solid var(--accent);
    outline-offset: -1px;
  }
  a.all {
    color: var(--accent);
    font-size: 13px;
    font-weight: 600;
    min-height: 0;
  }
  .name {
    flex: 1;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .num,
  .year {
    flex: none;
    color: var(--muted);
    font-size: 12px;
    font-variant-numeric: tabular-nums;
  }
  .num {
    min-width: 2.5em;
  }
  .logo,
  .poster {
    flex: none;
    display: flex;
    align-items: center;
    justify-content: center;
    overflow: hidden;
    border-radius: 4px;
    background: var(--hover);
  }
  .logo {
    width: 40px;
    height: 26px;
  }
  .logo img {
    max-width: 100%;
    max-height: 100%;
    object-fit: contain;
  }
  .poster {
    width: 30px;
    height: 45px;
  }
  .poster img {
    width: 100%;
    height: 100%;
    object-fit: cover;
  }
  .msg {
    margin: 0;
    padding: 10px 8px;
    color: var(--muted);
    font-size: 13px;
  }
  .msg.small {
    font-size: 12px;
    padding-top: 2px;
  }
</style>
