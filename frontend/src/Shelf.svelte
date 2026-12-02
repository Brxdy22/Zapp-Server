<script module>
  // Shared page cache for /api/vod/shelf: key id|seed|page -> {t, p: Promise}. 5 min TTL, in-flight
  // requests shared (two boxes or a remount never ask twice), failures dropped so a retry refetches.
  import { VG } from './vod.svelte.js';
  const TTL = 300000;
  const cache = new Map();
  // later / liked: the key carries the list generation, so a change there misses the cache; VG.n (dev76): a
  // finished index build misses it too (ids Dispatcharr dropped vanish from the rows)
  export function getPage(id, seed, page, gen = 0) {
    const k = `${id}|${seed ?? ''}|${page}|${gen}|${VG.n}`;
    const c = cache.get(k);
    if (c && Date.now() - c.t < TTL) return c.p;
    const q = new URLSearchParams({ id, page: String(page) });
    if (seed != null) q.set('seed', String(seed));
    const p = fetch(`/api/vod/shelf?${q}`).then((r) => {
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      return r.json();
    });
    p.catch(() => cache.delete(k));
    cache.delete(k);
    cache.set(k, { t: Date.now(), p });
    while (cache.size > 200) cache.delete(cache.keys().next().value);
    return p;
  }
</script>

<script>
  import { smooth } from './motion.js';
  // One Netflix-style row. Server mode (id): fetched lazily when within ~800px of the viewport, next
  // page when the end is within ~2 tiles, capped at MAX tiles. Static mode (items): renders the given
  // tiles ({key, href, onclick?, play?, info?, name, kind, id, backdrop?, poster, meta?, prog?, tag?}), no
  // fetch (+ cur / dim: collection rows mark the open title and dim finished parts). Landscape 16:9 tiles (backdrop art, else the poster cropped, else the name); rank: big
  // outlined numbers beside poster tiles (Top 10). Tile width comes from the row width (container
  // query), fixed aspect and skeleton tiles, so nothing shifts when data lands. Hover / keyboard focus:
  // shared Apple TV style lift (lift.js / lift.css: CSS transform + shadow, rAF-throttled pointer tilt).
  import { tick } from 'svelte';
  import { lift } from './lift.js';
  import { TV } from './tv.js';
  import { LT } from './later.svelte.js';
  import { LK } from './liked.svelte.js';
  import { t } from './i18n.svelte.js';
  import { whenIdle } from './similar.js';
  import { tileChips, chipTitle, infoChips } from './qbadge.js';
  import { refetchPages, mergePages } from './pages.js';

  let {
    id = '',
    seed = null,
    items = null,
    compact = false,
    rank = false,
    portrait = false, // poster tiles (2:3, poster art first, Apple TV style rows) instead of 16:9 backdrops
    top = null, // Map 'kind:id' -> popularity rank (1-10): small TOP 10 badge
    title = '',
    hideEmpty = false,
    grid = false, // View all page: tiles wrap into a grid, page scrolls it, up to 500 tiles
    virtual = false, // grid with a server total (svc:<name>:allnew|allpop): only the rows near the viewport
    // are in the DOM, pages fetched for what is shown (any scroll depth, no 500 cap)
    all = '', // href of this row's View all page (link beside the title)
    empty = null, // default: t('shelf.empty')
    oncount = null,
    onpick = null, // tile click with its card (title page: seed the next page), when the card has no onclick
    wait = false, // static row whose items are still loading (title page collection row): skeleton, no fetch
    idle = false, // first fetch in idle time once in range (Collections row: after the rows above, TV paint first)
    idList = null, // dev116: a titleList store ({ready, gen, has}) for a server row other than later / liked (Trakt)
  } = $props();

  const MAX = grid ? 500 : 60;
  const SKEL = [0, 1, 2, 3, 4, 5, 6];
  let list = $state.raw([]);
  let status = $state(items ? 'ok' : 'idle'); // idle | load | ok | err
  // static items that arrive after mount (wait): shown as soon as they are there
  $effect(() => {
    if (items && status !== 'ok') status = 'ok';
  });
  let seedName = $state('');
  let root = $state(null);
  let scroller = $state(null);
  let end = $state(null);
  let canL = $state(false);
  let canR = $state(false);
  let page = -1;
  let more = true;
  let busy = false;
  let dead = false;
  let endIo = null;
  let raf = 0;
  const seen = new Set();

  // Watch later / Liked rows: a removal leaves the row at once (the refetch after the server answer follows)
  const lst = $derived(items ? null : (idList ?? (id === 'later' ? LT : id === 'liked' ? LK : null)));
  const isLater = $derived(!!lst);
  // ---------- virtual grid state (grid + virtual only) ----------
  let cells = $state.raw([]); // sparse: index -> card, undefined = page not here yet
  let win = $state.raw({ a: 0, b: 0, pt: 0, pb: 0 }); // rendered index range + spacer heights (px)
  let per = 60;
  const asked = new Set(); // pages loaded or in flight
  let vraf = 0;
  const tiles = $derived(virtual ? cells : items ?? (isLater && lst.ready ? list.filter((c) => lst.has(c.kind, c.id)) : list));
  const head = $derived(title || (id === 'because' && seedName ? t('shelf.because', { name: seedName }) : ''));
  const untitled = $derived(t('shelf.untitled'));
  const hasHead = $derived(!!title || id === 'because');
  const isVoid = $derived((status === 'ok' || status === 'err') && !tiles.length);
  const keyOf = (c) => c.key ?? `${c.kind}:${c.id}`;
  const hrefOf = (c) => c.href ?? `#/vod/${c.kind === 'series' ? 'series' : 'movie'}/${c.id}`;
  const rankOf = (c, k) => (rank ? k + 1 : (top?.get(`${c.kind}:${c.id}`) ?? 0));
  const hide = (e) => {
    e.currentTarget.style.visibility = 'hidden';
    e.currentTarget.parentElement?.classList.add('noart');
  };

  // ---------- virtual grid ----------
  async function vpage(pg) {
    if (asked.has(pg) || dead) return;
    asked.add(pg);
    try {
      const j = await getPage(id, seed, pg);
      if (dead) return;
      const n = Math.max(0, j.total | 0);
      per = j.per > 0 ? j.per : per;
      const c = cells.length === n ? cells.slice() : Object.assign(new Array(n), cells.slice(0, n));
      const at = pg * per;
      (j.items || []).forEach((x, i) => at + i < n && x?.id != null && (c[at + i] = x));
      cells = c;
      if (pg === 0) {
        status = 'ok';
        if (!win.b) win = { a: 0, b: Math.min(n, per), pt: 0, pb: 0 };
      }
      vsched();
    } catch {
      asked.delete(pg);
      if (!dead && pg === 0) status = 'err';
    }
  }
  const vsched = () => virtual && !vraf && (vraf = requestAnimationFrame(vwin));
  // which rows are near the viewport: measured from the first rendered tile (columns and row height
  // follow the CSS container queries), one rAF per frame, state only touched when the range changes
  function vwin() {
    vraf = 0;
    const s = scroller;
    const n = cells.length;
    const t = s?.querySelector('.t');
    if (!s || !t || !n) return;
    const gap = parseFloat(getComputedStyle(s).columnGap) || 0;
    const rgap = parseFloat(getComputedStyle(s).rowGap) || 0;
    const cols = Math.max(1, Math.round((s.clientWidth + gap) / (t.offsetWidth + gap)));
    const rh = t.offsetHeight + rgap;
    if (!rh) return;
    const rows = Math.ceil(n / cols);
    const top = -s.getBoundingClientRect().top;
    const buf = Math.max(600, innerHeight);
    const r0 = Math.max(0, Math.min(rows - 1, Math.floor((top - buf) / rh)));
    const r1 = Math.max(r0 + 1, Math.min(rows, Math.ceil((top + innerHeight + buf) / rh)));
    const a = r0 * cols,
      b = Math.min(n, r1 * cols);
    const pt = r0 * rh,
      pb = (rows - r1) * rh;
    if (a !== win.a || b !== win.b || pt !== win.pt || pb !== win.pb) win = { a, b, pt, pb };
    for (let p = Math.floor(a / per), e = Math.floor((b - 1) / per); p <= e; p++) vpage(p);
  }
  const range = $derived.by(() => {
    if (!virtual) return null;
    const out = [];
    for (let k = win.a; k < win.b && k < cells.length; k++) out.push(k);
    return out;
  });
  $effect(() => {
    if (!virtual || !scroller) return;
    const on = () => vsched();
    addEventListener('scroll', on, { capture: true, passive: true });
    addEventListener('resize', on, { passive: true });
    const ro = new ResizeObserver(on);
    ro.observe(scroller);
    return () => {
      removeEventListener('scroll', on, { capture: true });
      removeEventListener('resize', on);
      ro.disconnect();
      cancelAnimationFrame(vraf);
      vraf = 0;
    };
  });

  // next page; the in-flight load is shared (TV Right at the row end waits for it)
  let inflight = null;
  function next() {
    if (virtual) return vpage(0);
    return (inflight ??= load().finally(() => (inflight = null)));
  }
  async function load() {
    if (busy || !more || dead || items) return;
    busy = true;
    const pg = page + 1;
    try {
      const g = laterGen;
      const j = await getPage(id, seed, pg, g);
      if (dead || g !== laterGen) return;
      const add = [];
      for (const c of j.items || []) {
        const k = keyOf(c);
        if (c.id == null || seen.has(k)) continue;
        seen.add(k);
        add.push(c);
      }
      list = add.length ? [...list, ...add].slice(0, MAX) : list;
      page = pg;
      more = !!j.more && list.length < MAX;
      if (pg === 0) seedName = j.seed?.name || '';
      status = 'ok';
    } catch {
      if (dead) return;
      more = false;
      if (pg === 0) status = 'err';
    } finally {
      busy = false;
    }
    // the end sentinel may still be in range (wide screen, short page): re-observe fires a fresh check
    if (more && endIo && end) {
      await tick();
      if (dead || !endIo || !end) return;
      endIo.unobserve(end);
      endIo.observe(end);
    }
  }

  // list changed: page 0 again in place (old tiles stay until it lands, no skeleton flash)
  // dev76: the same in place after an index build (VG.n), for every server row
  let laterGen = 0;
  // svelte-ignore state_referenced_locally
  let vg = VG.n;
  $effect(() => {
    const v = VG.n;
    const g = isLater ? lst.gen : laterGen;
    if (g === laterGen && v === vg) return;
    laterGen = g;
    vg = v;
    if (status === 'idle' || items) return; // not fetched yet: the first fetch reads the new list
    if (virtual) {
      // dev77: page 0 (the total) and every page the window shows now; the rest refetch when scrolled to
      asked.clear();
      const e = win.b ? Math.floor((win.b - 1) / per) : 0;
      for (let p = Math.floor(win.a / per); p <= e; p++) if (p) vpage(p);
      return vpage(0);
    }
    // dev77: every page the row (or View all grid) shows, swapped in at once: a deep grid keeps its depth
    const last = Math.max(0, page);
    refetchPages(0, last, (p) => getPage(id, seed, p, g))
      .then((js) => {
        if (dead || g !== laterGen || v !== vg) return;
        const add = mergePages(js, keyOf);
        seen.clear();
        for (const c of add) seen.add(keyOf(c));
        list = add.slice(0, MAX);
        page = last;
        more = !!js[js.length - 1]?.more && list.length < MAX;
        status = 'ok';
      })
      .catch(() => {});
  });

  // first page: only once the row comes near the viewport
  $effect(() => {
    if (items || wait || !root) return;
    dead = false;
    let stop = null;
    const io = new IntersectionObserver(
      (es) => {
        if (!es.some((e) => e.isIntersecting)) return;
        io.disconnect();
        if (status === 'idle') status = 'load';
        if (idle) stop = whenIdle(() => !dead && next());
        else next();
      },
      { rootMargin: '800px' },
    );
    io.observe(root);
    return () => {
      io.disconnect();
      stop?.();
      dead = true;
    };
  });

  // next pages: sentinel after the last tile, watched inside the row with ~2 tiles of margin
  $effect(() => {
    if (items || virtual || !scroller || !end) return;
    const io = new IntersectionObserver((es) => es.some((e) => e.isIntersecting) && next(), {
      root: grid ? null : scroller,
      rootMargin: grid ? '0px 0px 800px 0px' : `0px ${compact ? 220 : 480}px 0px 0px`,
    });
    io.observe(end);
    endIo = io;
    return () => {
      io.disconnect();
      if (endIo === io) endIo = null;
    };
  });

  $effect(() => {
    if (oncount && (status === 'ok' || status === 'err')) oncount(tiles.length);
  });
  $effect(() => () => cancelAnimationFrame(raf));

  // ---------- row arrows (state read on hover / scroll only, one rAF per frame) ----------
  function edges() {
    raf = 0;
    const s = scroller;
    if (!s) return;
    const l = s.scrollLeft > 4,
      r = s.scrollLeft + s.clientWidth < s.scrollWidth - 4;
    if (l !== canL) canL = l;
    if (r !== canR) canR = r;
  }
  const onScroll = () => raf || (raf = requestAnimationFrame(edges));
  // TV: Right on the last loaded tile of a row that has more waits for the next page, then moves on
  // (the end sentinel usually got it already). Bound only on TV rows; the web has no listener here.
  async function tvEnd(e) {
    if (e.key !== 'ArrowRight' || e.defaultPrevented || !more || dead) return;
    const a = e.target.closest?.('.t');
    if (!a || a.parentElement !== scroller || a.nextElementSibling !== end) return;
    e.preventDefault();
    await next();
    await tick();
    const nx = a.nextElementSibling;
    if (dead || document.activeElement !== a || !nx?.matches('.t')) return;
    const f = window.zappTV?.focus;
    f ? f(nx) : nx.focus({ preventScroll: true });
  }
  function page1(dir) {
    const s = scroller;
    const t = s?.querySelector('.t');
    if (!t) return;
    const step = t.offsetWidth + parseFloat(getComputedStyle(s).columnGap || '0');
    s.scrollBy({ left: dir * Math.max(1, Math.floor(s.clientWidth / step)) * step, behavior: smooth() });
  }
</script>

{#snippet badges(c, k)}
  {@const r = rankOf(c, k)}
  {@const qs = tileChips(c)}
  {#if r && r <= 10 && !rank}<span class="top" aria-label={t('shelf.top10', { n: r })}>TOP<b>10</b></span>{/if}
  {#if c.tag}<span class="tag">{c.tag}</span>{/if}
  {@const ic = infoChips(c)}
  {#if qs.length || ic.length}<span class="qbs">{#each qs as x}<span class="qb" title={chipTitle(x)}>{x}</span>{/each}{#each ic as x}<span class="qb" class:qn={x === 'new'} title={t(`badge.${x}Long`)}>{t(`badge.${x}`)}</span>{/each}</span>{/if}
  {#if c.prog != null}<div class="pbar" aria-hidden="true"><div style:transform={`scaleX(${c.prog})`}></div></div>{/if}
{/snippet}

{#snippet tile(c, k)}
  {@const src = portrait ? c.poster || c.backdrop : c.backdrop || c.poster}
  <a class="t lift" class:cur={c.cur} class:dim={c.dim} aria-current={c.cur ? 'page' : undefined} href={hrefOf(c)} onclick={c.onclick ?? (onpick ? () => onpick(c) : undefined)} data-i={k} aria-label={c.meta ? `${c.name || untitled}, ${c.meta}` : c.name || untitled}>
    <div class="art lift-art" class:noart={!src} class:poster={portrait ? !c.poster : !c.backdrop}>
      <span class="ph" aria-hidden="true">{c.name || untitled}</span>
      {#if src}
        <img {src} alt="" loading="lazy" decoding="async" onerror={hide} />
        {#if !portrait || !c.poster}<span class="nm" aria-hidden="true">{c.name || ''}</span>{/if}
      {/if}
      {@render badges(c, k)}
    </div>
    {#if c.meta}<span class="cap" aria-hidden="true">{c.meta}</span>{/if}
  </a>
{/snippet}

<div class="shelf" class:compact class:rank class:portrait class:grid class:gone={isVoid && hideEmpty} class:shelf-void={isVoid && !hideEmpty} bind:this={root}>
  {#if isVoid}
    {#if !hideEmpty}<p class="none">{status === 'err' ? t('shelf.error') : (empty ?? t('shelf.empty'))}</p>{/if}
  {:else}
    {#if hasHead}
      <div class="hd">
        <h3 aria-hidden={head ? undefined : 'true'}>{head || ' '}</h3>
        {#if all && tiles.length}<a class="all" data-nav-skip href={all}>{t('shelf.viewAll')}</a>{/if}
      </div>
    {/if}
    <!-- svelte-ignore a11y_no_static_element_interactions (arrow state refresh on hover) -->
    <div class="wrap" onpointerenter={edges}>
      <div
        class="scroller"
        data-nav-list
        bind:this={scroller}
        style:padding-top={virtual && win.pt ? `${win.pt + 2}px` : null}
        style:padding-bottom={virtual && win.pb ? `${win.pb + 2}px` : null}
        onscroll={onScroll}
        onkeydown={TV && !grid && !items && !virtual ? tvEnd : undefined}
        use:lift
      >
        {#if status === 'ok' && virtual}
          {#each range as k (k)}
            {@const c = cells[k]}
            {#if c}
              {@render tile(c, k)}
            {:else}
              <div class="t sk" aria-hidden="true"><div class="art"></div></div>
            {/if}
          {/each}
        {:else if status === 'ok'}
          {#each tiles as c, k (keyOf(c))}
            {#if rank}
              <a class="t lift" href={hrefOf(c)} onclick={c.onclick} data-i={k} aria-label={`${k + 1}. ${c.name || untitled}`}>
                <span class="num" aria-hidden="true">{k + 1}</span>
                <div class="art post lift-art">
                  <span class="ph" aria-hidden="true">{c.name || '?'}</span>
                  {#if c.poster}<img src={c.poster} alt="" loading="lazy" decoding="async" onerror={hide} />{/if}
                  {@render badges(c, k)}
                </div>
              </a>
            {:else}
              {@render tile(c, k)}
            {/if}
          {/each}
          <span class="end" bind:this={end} aria-hidden="true"></span>
        {:else}
          {#each SKEL as i (i)}
            <div class="t sk" aria-hidden="true">{#if rank}<span class="num"></span>{/if}<div class="art" class:post={rank}></div></div>
          {/each}
        {/if}
      </div>
      {#if status === 'ok'}
        <button type="button" class="nav l" class:on={canL} tabindex="-1" aria-label={t('catalog.scrollL')} onclick={() => page1(-1)}>
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M15 5l-7 7 7 7" /></svg>
        </button>
        <button type="button" class="nav r" class:on={canR} tabindex="-1" aria-label={t('catalog.scrollR')} onclick={() => page1(1)}>
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 5l7 7-7 7" /></svg>
        </button>
      {/if}
    </div>
  {/if}
</div>

<style>
  /* Netflix-style row: tile width from the row width (container query), page ground shows through */
  .shelf {
    min-width: 0;
    container-type: inline-size;
    content-visibility: auto;
    contain-intrinsic-size: auto 220px;
    --gap: 8px;
    --n: 2.3;
    --badge: var(--accent); /* site blue, not Netflix red; text on it: --on-accent */
  }
  @container (min-width: 520px) {
    .scroller {
      --n: 3.3;
    }
  }
  @container (min-width: 780px) {
    .scroller {
      --n: 4.25;
    }
  }
  @container (min-width: 1040px) {
    .scroller {
      --n: 5.2;
    }
  }
  @container (min-width: 1400px) {
    .scroller {
      --n: 6.2;
    }
  }
  /* portrait rows: 2:3 poster tiles, more per row (Apple TV style) */
  .portrait {
    contain-intrinsic-size: auto 300px;
  }
  .portrait .art {
    aspect-ratio: 2 / 3;
  }
  .portrait .art:not(.poster):not(.noart)::after {
    content: none;
  }
  .portrait .scroller {
    --n: 3.2;
  }
  @container (min-width: 520px) {
    .portrait .scroller {
      --n: 4.3;
    }
  }
  @container (min-width: 780px) {
    .portrait .scroller {
      --n: 5.3;
    }
  }
  @container (min-width: 1040px) {
    .portrait .scroller {
      --n: 6.3;
    }
  }
  @container (min-width: 1400px) {
    .portrait .scroller {
      --n: 8.2;
    }
  }
  .gone {
    display: none;
  }
  :global(.shelf) + .shelf {
    margin-top: 18px;
  }
  .hd {
    display: flex;
    align-items: baseline;
    gap: 14px;
    margin: 0 0 2px; /* scroller top padding adds the rest */
    min-width: 0;
  }
  .all {
    flex: none;
    font-size: 13px;
    font-weight: 600;
    color: var(--muted);
    text-decoration: none;
    opacity: 0.85;
  }
  .all:hover,
  .all:focus-visible {
    color: var(--accent);
    opacity: 1;
  }
  /* View all: tiles wrap into a grid (whole-number columns), the page scrolls, no arrows */
  .grid .scroller {
    flex-wrap: wrap;
    overflow: visible;
    padding: 2px 0; /* no clip in grid mode; the virtual spacers count on 2px */
    scroll-snap-type: none;
    row-gap: 18px;
    --n: 2;
  }
  .grid .end {
    flex-basis: 100%;
    height: 1px;
  }
  .grid .nav {
    display: none;
  }
  .grid {
    content-visibility: visible;
  }
  @container (min-width: 520px) {
    .grid .scroller {
      --n: 3;
    }
  }
  @container (min-width: 780px) {
    .grid .scroller {
      --n: 4;
    }
  }
  @container (min-width: 1040px) {
    .grid .scroller {
      --n: 5;
    }
  }
  @container (min-width: 1400px) {
    .grid .scroller {
      --n: 6;
    }
  }
  h3 {
    margin: 0 0 8px;
    font-size: clamp(16px, 1.5vw, 20px);
    font-weight: 700;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .none {
    margin: 0;
    font-size: 13px;
    color: var(--muted);
  }
  .wrap {
    position: relative;
  }
  .scroller {
    display: flex;
    gap: var(--gap);
    overflow-x: auto;
    overscroll-behavior-x: contain;
    scroll-snap-type: x proximity;
    scroll-behavior: smooth;
    scrollbar-width: none;
    /* room for the lifted tile (scale + rise + shadow) inside the row clip; static, so hover shifts nothing */
    padding: 8px 0 14px;
  }
  .scroller::-webkit-scrollbar {
    display: none;
  }
  .compact .scroller {
    --k: 1.45;
  }
  .t {
    --m: calc(var(--n) * var(--k, 1));
    flex: none;
    width: calc((100cqw - var(--gap) * (var(--m) - 1)) / var(--m));
    display: flex;
    flex-direction: column;
    gap: 4px;
    color: inherit;
    text-decoration: none;
    scroll-snap-align: start;
    outline: none;
  }
  .end {
    flex: none;
    width: 1px;
  }
  .art {
    position: relative;
    aspect-ratio: 16 / 9;
    border-radius: 6px;
    overflow: hidden;
    background: var(--hover);
    color: #fff;
  }
  .art img {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    object-fit: cover;
  }
  .art.poster img {
    object-position: center 22%;
  }
  .art::after {
    content: '';
    position: absolute;
    inset: 50% 0 0;
    background: linear-gradient(0deg, rgb(0 0 0 / 0.65), transparent);
    pointer-events: none;
  }
  .art.noart::after,
  .art.post::after,
  .sk .art::after {
    content: none;
  }
  .ph {
    position: absolute;
    inset: 0;
    display: grid;
    place-items: center;
    padding: 8px;
    text-align: center;
    font-size: 15px;
    font-weight: 700;
    line-height: 1.2;
    color: var(--muted);
    overflow: hidden;
  }
  .nm {
    position: absolute;
    left: 10px;
    right: 10px;
    bottom: 8px;
    z-index: 1;
    font-size: clamp(13px, 1.25cqw, 17px);
    font-weight: 800;
    line-height: 1.15;
    text-shadow: 0 1px 3px rgb(0 0 0 / 0.7);
    display: -webkit-box;
    -webkit-line-clamp: 2;
    line-clamp: 2;
    -webkit-box-orient: vertical;
    overflow: hidden;
  }
  .noart .nm {
    display: none;
  }
  .art:has(.tag) .nm {
    bottom: 26px;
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
    background: var(--badge);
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
  /* collection tiles (coll.js): cur = the title page's own movie (accent ring), dim = finished by this profile */
  .t.cur .art::before {
    content: '';
    position: absolute;
    inset: 0;
    z-index: 2;
    border: 2px solid var(--accent);
    border-radius: inherit;
    pointer-events: none;
  }
  .t.dim .art img {
    opacity: 0.45;
  }
  .t.dim:focus-visible .art img {
    opacity: 0.8;
  }
  .tag {
    position: absolute;
    left: 10px;
    bottom: 6px;
    z-index: 1;
    padding: 1px 6px;
    border-radius: 3px 3px 0 0;
    background: var(--badge);
    color: var(--on-accent);
    font-size: 11px;
    font-weight: 700;
    line-height: 16px;
    white-space: nowrap;
  }
  .post .tag {
    left: 50%;
    bottom: 0;
    transform: translateX(-50%);
  }
  .top {
    position: absolute;
    top: 0;
    right: 6px;
    z-index: 1;
    display: flex;
    flex-direction: column;
    align-items: center;
    padding: 2px 3px 3px;
    border-radius: 0 0 3px 3px;
    background: var(--badge);
    color: var(--on-accent);
    font-size: 7px;
    font-weight: 800;
    line-height: 1;
  }
  .top b {
    font-size: 12px;
  }
  .cap {
    font-size: 12px;
    color: var(--muted);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .sk .art {
    opacity: 0.6;
  }
  .pbar {
    position: absolute;
    left: 0;
    right: 0;
    bottom: 0;
    z-index: 1;
    height: 4px;
    background: rgb(255 255 255 / 0.3);
    overflow: hidden;
  }
  .pbar > div {
    height: 100%;
    background: var(--badge);
    transform-origin: left;
  }

  /* Top 10: big outlined rank number, poster tile overlapping its right side */
  .rank .t {
    flex-direction: row;
    align-items: stretch;
    gap: 0;
  }
  .num {
    flex: 0 0 46%;
    margin-right: -6%;
    display: flex;
    align-items: flex-end;
    justify-content: flex-end;
    font-size: calc((100cqw - var(--gap) * (var(--m) - 1)) / var(--m) * 0.8);
    font-weight: 900;
    line-height: 0.82;
    letter-spacing: -0.08em;
    color: var(--bg);
    -webkit-text-stroke: 3px color-mix(in srgb, var(--text) 45%, transparent);
    paint-order: stroke fill;
    user-select: none;
  }
  .art.post {
    flex: 1;
    aspect-ratio: 2 / 3;
  }

  /* row arrows: over the row edges, shown while hovering the row (never on touch) */
  .nav {
    position: absolute;
    top: 8px;
    bottom: 14px;
    width: 40px;
    z-index: 2;
    display: grid;
    place-items: center;
    padding: 0;
    border: 0;
    color: #fff;
    background: rgb(0 0 0 / 0.45);
    cursor: pointer;
    opacity: 0;
    pointer-events: none;
    transition: opacity 0.15s ease;
  }
  .nav.l {
    left: 0;
    border-radius: 6px 0 0 6px;
  }
  .nav.r {
    right: 0;
    border-radius: 0 6px 6px 0;
  }
  .wrap:hover .nav.on {
    opacity: 1;
    pointer-events: auto;
  }
  .nav:hover {
    background: rgb(0 0 0 / 0.65);
  }
  .nav svg {
    width: 26px;
    height: 26px;
    fill: none;
    stroke: currentColor;
    stroke-width: 2.6;
    stroke-linecap: round;
    stroke-linejoin: round;
    transition: transform 0.15s ease;
  }
  .nav:hover svg {
    transform: scale(1.2);
  }
  .wrap:has(.cap) .nav {
    bottom: 34px;
  }
  @media (hover: none) {
    .nav {
      display: none;
    }
  }
  @media (prefers-reduced-motion: reduce) {
    .scroller {
      scroll-behavior: auto;
    }
    .nav,
    .nav svg {
      transition: none;
    }
  }
</style>
