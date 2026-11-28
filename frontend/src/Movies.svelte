<script module>
  // Per kind (movie | series). keep: kept across title page visits, Back lands
  // on the same list/scroll; genres/cats: last lists, instant render next visit
  const KINDS = {
    movie: { api: '/api/vod/movies', q: '', hash: '#/movies', ss: 'zapp.movies', noun: 'movies', page: 'movie' },
    series: { api: '/api/vod/series', q: '?kind=series', hash: '#/series', ss: 'zapp.series', noun: 'series', page: 'series' },
  };
  for (const k of Object.values(KINDS)) {
    k.keep = { key: null, items: [], count: 0, more: false, page: 0, idx: true, vg: 0 };
    k.genres = null;
    k.cats = null;
  }
  const DEF = { sort: '', q: '', c: '', yf: '', yt: '', r: '', ws: '', g: [], gm: 'all', coll: false }; // dev52: no 4K chip (a saved q4k flag is dropped on read)
</script>

<script>
  import { untrack, tick } from 'svelte';
  import { seed, PL, loadPlayed, VG } from './vod.svelte.js';
  import { lift } from './lift.js';
  import ContCards from './ContCards.svelte';
  import { endWatch } from './endwatch.js';
  import { normQ, hiddenBy, searchAll } from './searchq.js';
  import { refetchPages, mergePages } from './pages.js';
  import { t, tp, lazy } from './i18n.svelte.js';
  import { parseFilter, filterApi, filterHash, yr, refineCount, okSort, okRating, okWatch, sortForQuery, REL, seriesMarks, seriesMark } from './vodfilter.js';
  import { rz, TV } from './tv.js';
  import { tileChips, chipTitle, infoChips } from './qbadge.js';
  import { savedSort, saveSort } from './sortpref.js';
  // Movies and Series tabs (kind): search, sort + filter bar, poster grid
  // (paged, loads as you scroll). Filters live in the hash (#/movies?sort=..,
  // #/series?..) so Back keeps them, and in sessionStorage so the tab link
  // restores them too. Own lazy chunk. Lists are $state.raw (replaced/appended,
  // never mutated deep). App remounts this per kind.
  let { kind = 'movie' } = $props();
  // svelte-ignore state_referenced_locally
  const K = KINDS[kind] || KINDS.movie;
  const keep = K.keep;
  // played marks on movie and series cards (Zapp + AerioTV progress): one small request per visit
  const movies = K.page === 'movie';
  loadPlayed();
  // series cards: finished episodes per series, rebuilt once per played-marks answer (not per card)
  const sm = $derived(movies ? null : seriesMarks(PL.d.e));
  const SS = K.ss;
  const noun = $derived(t(`vodfilter.noun.${K.noun}`));

  // the tab's saved Sort by (per profile, localStorage): what a list without sort= opens at
  let dsort = savedSort(K.page);
  function fromHash() {
    const o = readHash();
    if (!normQ(o.q)) o.sort = sortForQuery(o.sort, false, false, dsort); // Best match needs a query
    return o;
  }
  function readHash() {
    const i = location.hash.indexOf('?');
    if (i < 0) {
      try {
        const s = JSON.parse(sessionStorage.getItem(SS) || 'null');
        if (s) {
          delete s.q4k; // dev51 and older saved the 4K chip; ignored now
          return { ...DEF, ...s, sort: okSort(s.sort, dsort), r: okRating(s.r), ws: okWatch(s.ws), coll: movies && s.coll === true };
        }
      } catch {}
      return { ...DEF, sort: dsort };
    }
    return parseFilter(new URLSearchParams(location.hash.slice(i + 1)), dsort, movies);
  }

  const f = $state(fromHash());
  // a new search starts at Best match (theme search rank); clearing it goes back to the default sort
  let hadQ = !!normQ(f.q);
  $effect(() => {
    const has = !!normQ(f.q);
    untrack(() => {
      if (has !== hadQ) f.sort = sortForQuery(f.sort, hadQ, has, dsort);
      hadQ = has;
    });
  });
  let items = $state.raw([]);
  let count = $state(0);
  let hid = $state(0); // dev80: query matches the filters hide (the Dashboard search box shows them)
  let more = $state(false);
  let loading = $state(false);
  let error = $state('');
  let idx = $state(true); // false: index still building, Dispatcharr fallback (search only)
  let genres = $state.raw(K.genres || []);
  let cats = $state.raw(K.cats || []);
  let catRow = $state();
  let instant = false; // a category tap reloads at once (no typing debounce)
  let fill = $state(null);
  let open = $state(false); // filter panel on phones
  let gOpen = $state(false); // genre popover
  let sentinel;
  let box;
  let page = 0;
  let gen = 0;

  const YEARS = Array.from({ length: new Date().getFullYear() + 2 - 1900 }, (_, i) => new Date().getFullYear() + 1 - i);
  const api = () => filterApi(f); // API query (without page) and the hash query, both from the filter state
  const hashQ = () => filterHash(f, dsort);
  const key = $derived(api());
  const active = $derived(
    (yr(f.yf) ? 1 : 0) + (yr(f.yt) ? 1 : 0) + f.g.length + (f.coll ? 1 : 0),
  );
  const refined = $derived(refineCount(f));

  // Refine menu: own lazy chunk, fetched on first hover/focus/open of a pill
  let Menu = $state(null);
  let menuAt = $state(null); // anchor pill while open
  let sortBtn = $state();
  let refBtn = $state();
  let menuP = null;
  const warm = () => (menuP ||= import('./VodMenu.svelte').then((m) => (Menu = m.default)));
  function toggleMenu(el) {
    if (menuAt === el) return (menuAt = null);
    warm();
    menuAt = el;
  }
  function closeMenu(focus) {
    const el = menuAt;
    menuAt = null;
    if (focus) el?.focus();
  }
  // dev111 (F3): Refine > Save as home row: name dialog (own lazy chunk + 'smart' strings), saved in profile prefs
  let Save = $state(null);
  let saveName = $state('');
  let savedMsg = $state(false);
  async function openSave() {
    const [m, sm] = await Promise.all([lazy(import('./SmartName.svelte'), 'smart'), import('./smartrows.js')]);
    saveName = sm.suggestName(f, K.page === 'series' ? 'series' : 'movie', t);
    Save = m.default;
  }
  async function saveRow(name) {
    const { saveRow: put } = await import('./smartrows.svelte.js');
    const ok = await put(name, K.page === 'series' ? 'series' : 'movie', { ...f, g: [...f.g] });
    if (!ok) return 'error';
    Save = null;
    savedMsg = true;
    setTimeout(() => (savedMsg = false), 3000);
    return '';
  }
  function setRefine(field, v) {
    if (f[field] === v) return;
    if (field === 'sort') {
      saveSort(K.page, v); // kept for this tab and profile (not Best match)
      if (v !== REL) dsort = v;
    }
    instant = true; // a menu pick reloads at once
    f[field] = v;
  }

  async function load(reset) {
    const k = key;
    const vgAt = VG.n;
    // next page only of the list on screen: mid-typing the key is already the new
    // query (its reset is still debounced), its page 2 must not land on the old list
    if (!reset && (loading || refreshing || k !== keep.key)) return;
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
      hid = hiddenBy(d);
      more = d.more;
      idx = !!d.index;
      items = reset ? d.items : [...items, ...d.items];
      keep.key = k;
      keep.vg = vgAt;
    } catch {
      if (my === gen) error = t('vodfilter.error', { noun });
    } finally {
      if (my === gen) loading = false;
    }
    // sentinel may still be in range (page did not fill the view, or its report came
    // while this page loaded): once the page is in the DOM, ask for a fresh report
    if (my === gen && more && !error) {
      await tick();
      if (my === gen) end?.rearm();
    }
  }

  // Filter change: hash + session updated, first page again (debounced for typing)
  let tmr = 0;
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
        if (keep.key === k && keep.items.length && keep.vg === VG.n) ({ items, count, more, page, idx, hid = 0 } = keep);
        else load(true);
        return;
      }
      clearTimeout(tmr);
      tmr = setTimeout(
        () => {
          box.scrollTop = 0;
          load(true);
        },
        instant ? 0 : 220,
      );
      instant = false;
      return () => clearTimeout(tmr);
    });
  });

  // dev76: an index build finished (VG.n): the first page again in place (cards stay until it lands).
  // dev77: a list scrolled deeper gets every page it shows again, swapped in at once when all landed (same
  // length give or take the titles that went: no jump to the top, no shrink to page 1)
  // svelte-ignore state_referenced_locally
  let vgSeen = VG.n;
  $effect(() => {
    const v = VG.n;
    if (v === vgSeen) return;
    vgSeen = v;
    untrack(() => {
      if (loading || refreshing) return;
      if (page <= 1) return load(true);
      refresh(page);
    });
  });
  async function refresh(last) {
    const k = key;
    const my = gen;
    const vgAt = VG.n;
    refreshing = true; // not rendered: no "Loading" line, the page height stays put
    try {
      const ds = await refetchPages(1, last, async (p) => {
        const r = await fetch(`${K.api}?page=${p}${k ? '&' + k : ''}`);
        if (!r.ok) throw new Error(r.status);
        return r.json();
      });
      if (my !== gen || k !== key) return;
      const d = ds[ds.length - 1];
      items = mergePages(ds, (c) => `${c.kind || ''}:${c.id}`);
      page = d.page;
      count = d.count;
      hid = hiddenBy(d);
      more = d.more;
      keep.key = k;
      keep.vg = vgAt;
    } catch {
      // keep what is shown; the next visit loads fresh (keep.vg)
    } finally {
      refreshing = false;
    }
  }
  let refreshing = false;

  // Next page when the sentinel nears the viewport (load() rearms it after each page)
  let end = null;
  $effect(() => {
    const w = (end = endWatch(sentinel, () => more && !loading && load(false)));
    return () => {
      w.stop();
      if (end === w) end = null;
    };
  });

  // Genres (once per session) + TMDB fill progress (polled only while filling)
  $effect(() => {
    let alive = true;
    let tid = 0;
    fetch('/api/vod/genres' + K.q) // ETag: usually a 304
      .then((r) => r.json())
      .then((d) => {
        if (!alive) return;
        genres = K.genres = d.genres || [];
      })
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
          if (r.left < c.left || r.right > c.right) catRow.scrollLeft += (r.left - c.left - (c.width - r.width) / 2) / rz();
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

  $effect(() => () => Object.assign(keep, { items, count, more, page, idx, hid }));

  function toggleGenre(name) {
    f.g = f.g.includes(name) ? f.g.filter((x) => x !== name) : [...f.g, name];
  }
  function reset() {
    Object.assign(f, { ...DEF, q: f.q, sort: f.sort, c: f.c, r: f.r, ws: f.ws });
  }
  function pick(c) {
    if (f.c === c) return;
    instant = true;
    f.c = c;
  }
  const filling = $derived(fill && fill.on && fill.pct < 100 ? t('vodfilter.filling', { pct: Math.floor(fill.pct) }) : '');

  // TV: Continue watching sits left under the header, so the D-pad's spatial pick would skip it from the
  // right half: Down from the header's last row and Up from the grid's first row land on its first card
  const cwCard = () => box?.querySelector('.cw .card');
  function cwDown(e) {
    if (e.key !== 'ArrowDown' || e.defaultPrevented) return;
    const last = e.currentTarget.querySelector('.cats') ? e.target.closest('.cats') : e.target.closest('.top') && !open;
    const c = last && cwCard();
    if (!c) return;
    e.preventDefault();
    c.focus();
  }
  // TV grid keys: Up from the first row into Continue watching; Down on the last loaded row of a list that has
  // more waits for the next page (the sentinel usually got it already), then moves down a row
  function gridKey(e) {
    if (e.key === 'ArrowUp') return cwUp(e);
    if (e.key !== 'ArrowDown' || e.defaultPrevented || !more || error) return;
    const g = e.currentTarget;
    const a = e.target.closest('.card');
    if (!a || a.parentElement !== g || a.offsetTop !== g.lastElementChild?.offsetTop) return;
    e.preventDefault();
    downNext(g, a);
  }
  async function downNext(g, a) {
    const n = items.length;
    const my = gen;
    for (let i = 0; i < 80 && items.length === n && more && !error && my === gen; i++) {
      if (!loading) load(false);
      await new Promise((r) => setTimeout(r, 100));
    }
    await tick();
    if (document.activeElement !== a || my !== gen || items.length === n) return;
    const cards = [...g.children];
    const i = cards.indexOf(a);
    const top = cards[0]?.offsetTop;
    let cols = 0;
    while (cols < cards.length && cards[cols].offsetTop === top) cols++;
    const nx = cards[Math.min(i + Math.max(1, cols), cards.length - 1)];
    if (nx && nx !== a) (window.zappTV?.focus || ((el) => el.focus()))(nx);
  }
  function cwUp(e) {
    if (e.key !== 'ArrowUp' || e.defaultPrevented) return;
    const a = e.target.closest('.card');
    const c = a && a.offsetTop === e.currentTarget.firstElementChild?.offsetTop && cwCard();
    if (!c) return;
    e.preventDefault();
    c.focus();
  }
</script>

<svelte:window onclick={(e) => gOpen && !e.target.closest?.('.genres') && (gOpen = false)} />

{#if Menu && menuAt}
  <Menu anchor={menuAt} sort={f.sort} r={f.r} ws={f.ws} {idx} hasQ={!!normQ(f.q)} onset={setRefine} onclose={closeMenu} onsaverow={openSave} />
{/if}
{#if Save}<Save value={saveName} onsave={saveRow} oncancel={() => (Save = null)} />{/if}
{#if savedMsg}<p class="srsaved" role="status">{t('smart.saved')}</p>{/if}

<div class="vod" bind:this={box}>
  <!-- svelte-ignore a11y_no_static_element_interactions (TV D-pad: down into Continue watching) -->
  <header onkeydown={TV ? cwDown : undefined}>
    <div class="top">
      <input type="search" placeholder={t('vodfilter.search', { noun })} bind:value={f.q} aria-label={t('vodfilter.search', { noun })}
        autocomplete="off" spellcheck="false" />
      <div class="pills">
        <button
          class="pill"
          bind:this={sortBtn}
          aria-haspopup="menu"
          aria-expanded={menuAt === sortBtn}
          aria-label={t('vodfilter.sortAria', { sort: t(`vodfilter.sort.${f.sort}`) })}
          disabled={!idx}
          onpointerenter={warm}
          onfocus={warm}
          onclick={() => toggleMenu(sortBtn)}
        >
          <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M2 4h12M4 8h8M6 12h4" /></svg>
          <b>{t(`vodfilter.pill.${f.sort}`)}</b>
        </button>
        <button
          class="pill"
          class:on={refined}
          bind:this={refBtn}
          aria-haspopup="menu"
          aria-expanded={menuAt === refBtn}
          onpointerenter={warm}
          onfocus={warm}
          onclick={() => toggleMenu(refBtn)}
        >
          <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M2 4.5h7M12 4.5h2M2 11.5h2M7 11.5h7" /><circle cx="10.5" cy="4.5" r="1.6" /><circle cx="5.5" cy="11.5" r="1.6" /></svg>
          <b>{t('vodfilter.refine')}{refined ? ` (${refined})` : ''}</b>
          <svg class="cv" viewBox="0 0 16 16" aria-hidden="true"><path d="M4.5 6.5L8 10l3.5-3.5" /></svg>
        </button>
      </div>
      <button class="ftoggle" class:on={active} onclick={() => (open = !open)} aria-expanded={open}>
        {t('vodfilter.filters')}{active ? ` (${active})` : ''}
      </button>
    </div>
    <div class="filters" class:open>
      <label class="years">
        <span>{t('vodfilter.year')}</span>
        <select aria-label={t('vodfilter.from')} bind:value={f.yf} disabled={!idx}>
          <option value="">{t('vodfilter.from')}</option>
          {#each YEARS as y (y)}<option value={String(y)}>{y}</option>{/each}
        </select>
        <span>–</span>
        <select aria-label={t('vodfilter.to')} bind:value={f.yt} disabled={!idx}>
          <option value="">{t('vodfilter.to')}</option>
          {#each YEARS as y (y)}<option value={String(y)}>{y}</option>{/each}
        </select>
      </label>
      <!-- svelte-ignore a11y_no_noninteractive_element_interactions (Esc / TV Back closes the popover) -->
      <details class="genres" bind:open={gOpen} onkeydown={(e) => {
        if (e.key !== 'Escape' || !gOpen) return;
        e.preventDefault();
        gOpen = false;
        e.currentTarget.querySelector('summary')?.focus();
      }}>
        <summary class:on={f.g.length}>{t('vodfilter.genres')}{f.g.length ? ` (${f.g.length})` : ''}</summary>
        <div class="pop">
          {#if f.g.length > 1}
            <div class="gm">
              <button class:on={f.gm === 'all'} onclick={() => (f.gm = 'all')}>{t('vodfilter.matchAll')}</button>
              <button class:on={f.gm === 'any'} onclick={() => (f.gm = 'any')}>{t('vodfilter.matchAny')}</button>
            </div>
          {/if}
          <div class="chips">
            {#each genres as g (g.name)}
              <button class="chip" class:on={f.g.includes(g.name)} onclick={() => toggleGenre(g.name)}>{g.name}</button>
            {:else}
              <span class="muted">{t('vodfilter.noGenres')}</span>
            {/each}
          </div>
        </div>
      </details>
      {#if movies}
        <button class="incoll" class:on={f.coll} aria-pressed={f.coll} disabled={!idx} onclick={() => {
          instant = true;
          f.coll = !f.coll;
        }}>{t('vodfilter.inColl')}</button>
      {/if}
      {#if active}<button class="link" onclick={reset}>{t('vodfilter.reset')}</button>{/if}
    </div>
    {#if cats.length && idx}
      <div class="cats" data-nav-row bind:this={catRow} role="toolbar" aria-label={t('vodfilter.categories')}>
        <button class="chip" class:on={!f.c} onclick={() => pick('')}>{t('vodfilter.all')}</button>
        {#each cats as c (c.name)}
          <button class="chip" class:on={f.c === c.name} onclick={() => pick(c.name)}
            >{c.name}<small>{c.count.toLocaleString()}</small></button
          >
        {/each}
      </div>
    {/if}
    <div class="count">
      {count ? tp(`vodfilter.count.${K.noun}`, count, { count: count.toLocaleString() }) : ''}
      {#if !idx}<span> · {t('vodfilter.building')}</span>{/if}
      {#if filling}<span title={t('vodfilter.fillingTip')}> · {filling}</span>{/if}
      {#if hid && normQ(f.q)}<span class="hid" role="status">{count ? ' · ' : ''}{tp('vodfilter.hidden', hid, { count: hid.toLocaleString() })}
          <button type="button" class="all" onclick={() => { instant = true; searchAll(f); }}>{t('vodfilter.searchAll', { noun })}</button></span>{/if}
    </div>
  </header>

  {#if !normQ(f.q) && !active && !f.c}<ContCards kind={movies ? 'movie' : 'episode'} />{/if}

  <!-- svelte-ignore a11y_no_static_element_interactions (TV D-pad: up into Continue watching, down waits for the next page) -->
  <div class="grid" data-nav-list data-nav-grid use:lift onkeydown={TV ? gridKey : undefined}>
    {#each items as m (m.id)}
      {@const pm = movies ? PL.d.m[m.id] : sm[m.id] != null ? [seriesMark(sm[m.id], m.episodes)] : null}
      <a class="card lift" href={`#/vod/${K.page}/${m.id}`} title={m.name} onclick={() => seed.set(`${K.page}:${m.id}`, m)}>
        <div class="poster lift-art">
          {#if m.poster}<img src={`/api/vod/poster/${m.poster}`} alt="" loading="lazy" decoding="async" />{/if}
          {#if m.q || m.qs || m.sb || m.nw}<span class="qbs">{#each tileChips(m) as x}<span class="qb" title={chipTitle(x)}>{x}</span>{/each}{#each infoChips(m) as x}<span class="qb" class:qn={x === 'new'} title={t(`badge.${x}Long`)}>{t(`badge.${x}`)}</span>{/each}</span>{/if}
          {#if pm}{#if pm[0] >= 1}<span class="pl" title={t('vodfilter.watch.watched')}>✓</span>{:else}<span class="bar"><i style:width={`${pm[0] * 100}%`}></i></span>{/if}{/if}
        </div>
        <div class="name">{m.name}</div>
        <div class="meta">{m.year ?? ''}{m.rating ? ` · ★ ${m.rating}` : ''}</div>
      </a>
    {/each}
  </div>
  {#if error}<p class="msg">{error}</p>{/if}
  {#if loading}<p class="msg">{t('vodfilter.loading')}</p>{/if}
  {#if !loading && !items.length && !error && !hid}<p class="msg">{t('vodfilter.none', { noun })}</p>{/if}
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
    max-width: 780px;
  }
  .top input {
    flex: 1;
    min-width: 0;
  }
  /* inset ring: the page scroller clips an outside ring at its edge */
  input:focus,
  input:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: -2px;
    border-color: transparent;
  }
  input,
  select,
  summary,
  .incoll,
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
  select:disabled,
  .incoll:disabled {
    opacity: 0.5;
  }
  .years {
    display: flex;
    align-items: center;
    gap: 4px;
    font-size: 0.85rem;
    color: var(--muted);
  }
  .years select {
    appearance: none;
    -webkit-appearance: none;
    padding: 7px 30px 7px 14px;
    border-radius: 999px;
    font-weight: 600;
    cursor: pointer;
    background-color: var(--surface);
    background-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16' fill='none' stroke='%23999' stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M4.5 6.5L8 10l3.5-3.5'/%3E%3C/svg%3E");
    background-repeat: no-repeat;
    background-position: right 9px center;
    background-size: 14px;
    transition: background-color 0.12s;
  }
  .years select:hover:not(:disabled) {
    background-color: var(--hover);
  }
  .years select:focus {
    background-color: var(--hover);
  }
  /* like the pills: no ring on a mouse click (the filled background shows it is active); keyboard / D-pad gets
     the inset ring (S6: it had none) */
  .years select:focus:not(:focus-visible) {
    outline: none;
  }
  .years select:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: -2px;
  }
  .ftoggle {
    display: none;
    cursor: pointer;
  }
  .pills {
    display: flex;
    gap: 8px;
  }
  .pill {
    display: inline-flex;
    align-items: center;
    gap: 7px;
    padding: 7px 14px;
    border-radius: 999px;
    border: 1px solid var(--border);
    background: var(--surface);
    color: var(--text);
    font: inherit;
    font-size: 0.85rem;
    white-space: nowrap;
    cursor: pointer;
    transition: background-color 0.12s;
  }
  .pill b {
    font-weight: 600;
  }
  .pill:hover:not(:disabled),
  .pill[aria-expanded='true'] {
    background: var(--hover);
  }
  .pill:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 2px;
  }
  .pill:disabled {
    opacity: 0.5;
    cursor: default;
  }
  .pill.on {
    border-color: var(--accent);
    color: var(--accent);
  }
  .pill svg {
    width: 15px;
    height: 15px;
    flex: none;
    fill: none;
    stroke: currentColor;
    stroke-width: 1.6;
    stroke-linecap: round;
  }
  .pill .cv {
    width: 12px;
    height: 12px;
    opacity: 0.7;
    transition: transform 0.15s;
  }
  .pill[aria-expanded='true'] .cv {
    transform: rotate(180deg);
  }
  @media (prefers-reduced-motion: reduce) {
    .pill,
    .pill .cv {
      transition: none;
    }
  }
  .ftoggle.on,
  .incoll.on,
  summary.on {
    border-color: var(--accent);
    color: var(--accent);
  }
  .genres {
    position: relative;
  }
  .incoll {
    cursor: pointer;
    white-space: nowrap;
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
  .hid .all {
    margin-left: 6px;
    padding: 2px 10px;
    border: 1px solid var(--accent);
    border-radius: 999px;
    background: none;
    color: var(--accent);
    font: inherit;
    cursor: pointer;
  }
  .hid .all:hover {
    background-color: var(--accent-soft);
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
  /* quality badge from the server's display title (titles.py: "4K-NF - X" -> "X" + 4K) */
  .qbs {
    position: absolute;
    top: 6px;
    left: 6px;
    z-index: 1;
    display: flex;
    gap: 3px;
    pointer-events: none;
  }
  .qb.qn {
    background: var(--accent);
    color: var(--on-accent);
  }
  .qb {
    padding: 0 4px;
    border-radius: 3px;
    background: rgba(0, 0, 0, 0.72);
    color: #fff;
    font-size: 10px;
    font-weight: 800;
    line-height: 15px;
    letter-spacing: 0.03em;
    pointer-events: none;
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
    .top input {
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
  .srsaved {
    position: fixed;
    left: 50%;
    bottom: calc(24px + env(safe-area-inset-bottom, 0px));
    transform: translateX(-50%);
    z-index: 80;
    margin: 0;
    padding: 8px 16px;
    border-radius: 999px;
    background: var(--panel);
    border: 1px solid var(--border);
    color: var(--text);
  }
</style>
