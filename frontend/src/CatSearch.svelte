<script>
  // Catalog tab search box: live channels, movies, series and people in one type-ahead (GET /api/search?q=).
  // Movies/series also match by theme (keywords, cast, plot, related words, typos: backend themes.py); a
  // theme match carries a small 'why' chip. Nothing runs until the user types; 180 ms debounce, a newer query
  // aborts the older request, the panel holds at most 8 rows per group (+ "See all" links). Arrows move,
  // Enter opens, Esc closes, a click outside closes.
  import { t, tp } from './i18n.svelte.js';
  import { buildRows, totalOf, whyChip } from './searchrows.js';
  import { TV } from './tv.js';
  import { normQ } from './searchq.js';

  const MIN = 2;
  const WAIT = 180;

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
  // flat list of navigable rows (render order): channels, movies (+ see all), series (+ see all), people
  const rows = $derived(buildRows(res));
  const total = $derived(totalOf(res));
  const idx = $derived(new Map(rows.map((r, i) => [r.key, i])));
  const dept = (d) => t(`search.dept.${d === 'd' || d === 'c' ? d : 'a'}`);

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
    const text = normQ(q); // same cleanup as the Movies / Series grids (searchq.js)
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
    // TV: the rows take real focus (D-pad nav, OK opens); Down or the keyboard's action key goes to the first
    if (TV) {
      if ((e.key === 'ArrowDown' || e.key === 'Enter') && !e.isComposing && rows.length && q.trim().length >= MIN) {
        e.preventDefault();
        open = true;
        requestAnimationFrame(() => panel?.querySelector('[data-i="0"]')?.focus());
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
  // TV rows: Up from the first goes back to the box, the panel keeps the D-pad (no jump to the page under
  // it), Back closes it and goes back to the box
  function tvKey(e) {
    const i = +(e.target.dataset?.i ?? -1);
    if (i < 0) return;
    if (e.key === 'Escape') {
      e.preventDefault();
      input?.focus(); // first: its focus handler reopens the panel
      close();
    } else if (e.key === 'ArrowUp' && i === 0) {
      e.preventDefault();
      input?.focus();
    } else if (e.key === 'ArrowDown' && i === rows.length - 1) e.preventDefault();
    else if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') e.preventDefault();
  }
  // TV: focus leaving the box and its rows closes the panel (not into a row's action menu, ActMenu .am)
  const inMenu = (el) => !!el?.closest?.('.am');
  function tvOut(e) {
    if (root && !root.contains(e.relatedTarget) && !inMenu(e.relatedTarget)) close();
  }
  function onfocus() {
    if (q.trim().length >= MIN && (res || busy)) open = true;
  }
  // click outside closes: listener only while the panel is open
  $effect(() => {
    if (!open) return;
    const down = (e) => {
      if (root && !root.contains(e.target) && !inMenu(e.target)) close();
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
    data-nav={TV || undefined}
    onclick={(e) => {
      e.preventDefault();
      go(r);
    }}
  >
    {#if r.all}
      {t(`search.seeAll.${r.t}`, { n: r.n.toLocaleString() })}
    {:else if r.t === 'ch'}
      <span class="logo">{#if r.c.logo}<img src={r.c.logo} alt="" loading="lazy" decoding="async" onerror={hide} />{/if}</span>
      {#if r.c.number}<span class="num">{r.c.number}</span>{/if}
      <span class="name">{r.c.name}</span>
    {:else if r.t === 'people'}
      <span class="photo">{#if r.c.photo}<img src={r.c.photo} alt="" loading="lazy" decoding="async" onerror={hide} />{/if}</span>
      <span class="txt">
        <span class="name">{r.c.name}</span>
        <span class="sub">{dept(r.c.dept)} · {tp('search.titles', r.c.n)}</span>
      </span>
    {:else}
      {@const w = whyChip(r.c.why)}
      <span class="poster">{#if r.c.poster}<img src={r.c.poster} alt="" loading="lazy" decoding="async" onerror={hide} />{/if}</span>
      <span class="txt">
        <span class="name">{r.c.name}</span>
        {#if w}<span class="why">{t(w[0], w[1])}</span>{/if}
      </span>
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

<div class="cs" bind:this={root} onkeydown={TV ? tvKey : undefined} onfocusout={TV ? tvOut : undefined}>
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
    placeholder={t('search.placeholder')}
    aria-label={t('search.aria')}
    role="combobox"
    aria-autocomplete="list"
    aria-expanded={open}
    aria-controls="cs-panel"
    aria-activedescendant={open && act >= 0 ? optId(act) : undefined}
    autocomplete="off"
    spellcheck="false"
  />
  {#if open}
    <div class="panel" id="cs-panel" role="listbox" aria-label={t('search.results')} bind:this={panel}>
      {#if res && shown}
        {#if total}
          {@render group(t('search.group.channels'), res.channels, rows.filter((r) => r.t === 'ch'))}
          {@render group(t('search.group.movies'), res.movies, rows.filter((r) => r.t === 'movies'))}
          {@render group(t('search.group.series'), res.series, rows.filter((r) => r.t === 'series'))}
          {#if res.people}{@render group(t('search.group.people'), res.people, rows.filter((r) => r.t === 'people'))}{/if}
        {:else}
          <p class="msg">{t('search.none', { q: shown })}</p>
        {/if}
        {#if res.ready === false}<p class="msg small">{t('search.building')}</p>
        {:else if res.learn != null}<p class="msg small">{t('search.learning', { pct: Math.floor(res.learn) })}</p>{/if}
      {:else if busy}
        <p class="msg">{t('search.searching')}</p>
      {:else}
        <p class="msg">{t('search.failed')}</p>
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
  /* inset 2px ring (border + shadow): the 1px border colour alone was too thin to see (S6) */
  input:focus {
    outline: none;
    border-color: var(--accent);
    box-shadow: inset 0 0 0 1px var(--accent);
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
  .txt {
    flex: 1;
    min-width: 0;
    display: flex;
    flex-direction: column;
    gap: 2px;
  }
  .name,
  .sub {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  a > .name {
    flex: 1;
    min-width: 0;
  }
  .sub {
    color: var(--muted);
    font-size: 12px;
  }
  .why {
    align-self: flex-start;
    max-width: 100%;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    padding: 1px 7px;
    border-radius: 999px;
    background: var(--hover);
    color: var(--muted);
    font-size: 11px;
    line-height: 16px;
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
  .poster,
  .photo {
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
  .poster img,
  .photo img {
    width: 100%;
    height: 100%;
    object-fit: cover;
  }
  .photo {
    width: 32px;
    height: 32px;
    border-radius: 50%;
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
