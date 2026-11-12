<script module>
  // Shared page cache for /api/vod/shelf: key id|seed|page -> {t, p: Promise}. 5 min TTL, in-flight
  // requests shared (two boxes or a remount never ask twice), failures dropped so a retry refetches.
  const TTL = 300000;
  const cache = new Map();
  // later / liked: the key carries the list generation, so a change there misses the cache
  export function getPage(id, seed, page, gen = 0) {
    const k = `${id}|${seed ?? ''}|${page}|${gen}`;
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
  // One Netflix-style row. Server mode (id): fetched lazily when within ~800px of the viewport, next
  // page when the end is within ~2 tiles, capped at MAX tiles. Static mode (items): renders the given
  // tiles ({key, href, onclick?, play?, info?, name, kind, id, backdrop?, poster, meta?, prog?, tag?}), no
  // fetch. Landscape 16:9 tiles (backdrop art, else the poster cropped, else the name); rank: big
  // outlined numbers beside poster tiles (Top 10). Tile width comes from the row width (container
  // query), fixed aspect and skeleton tiles, so nothing shifts when data lands. Hover / keyboard focus:
  // Apple TV style lift (CSS transform + shadow only); a soft pointer tilt via delegated listeners, at
  // most one style write per frame and one rect read per tile entered. No per-tile handlers or state.
  import { tick } from 'svelte';
  import { LT } from './later.svelte.js';
  import { LK } from './liked.svelte.js';

  let {
    id = '',
    seed = null,
    items = null,
    compact = false,
    rank = false,
    top = null, // Map 'kind:id' -> popularity rank (1-10): small TOP 10 badge
    title = '',
    hideEmpty = false,
    grid = false, // View all page: tiles wrap into a grid, page scrolls it, up to 500 tiles
    virtual = false, // grid with a server total (svc:<name>:allnew|allpop): only the rows near the viewport
    // are in the DOM, pages fetched for what is shown (any scroll depth, no 500 cap)
    all = '', // href of this row's View all page (link beside the title)
    empty = 'None in library',
    oncount = null,
  } = $props();

  const MAX = grid ? 500 : 60;
  const SKEL = [0, 1, 2, 3, 4, 5, 6];
  let list = $state.raw([]);
  let status = $state(items ? 'ok' : 'idle'); // idle | load | ok | err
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
  const lst = $derived(items ? null : id === 'later' ? LT : id === 'liked' ? LK : null);
  const isLater = $derived(!!lst);
  // ---------- virtual grid state (grid + virtual only) ----------
  let cells = $state.raw([]); // sparse: index -> card, undefined = page not here yet
  let win = $state.raw({ a: 0, b: 0, pt: 0, pb: 0 }); // rendered index range + spacer heights (px)
  let per = 60;
  const asked = new Set(); // pages loaded or in flight
  let vraf = 0;
  const tiles = $derived(virtual ? cells : items ?? (isLater && lst.ready ? list.filter((c) => lst.has(c.kind, c.id)) : list));
  const head = $derived(title || (id === 'because' && seedName ? `Because you watched ${seedName}` : ''));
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

  async function next() {
    if (virtual) return vpage(0);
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
  let laterGen = 0;
  $effect(() => {
    if (!isLater) return;
    const g = lst.gen;
    if (g === laterGen) return;
    laterGen = g;
    if (status === 'idle') return; // not fetched yet: the first fetch reads the new list
    getPage(id, seed, 0, g)
      .then((j) => {
        if (dead || g !== laterGen) return;
        seen.clear();
        const add = [];
        for (const c of j.items || []) {
          const k = keyOf(c);
          if (c.id == null || seen.has(k)) continue;
          seen.add(k);
          add.push(c);
        }
        list = add.slice(0, MAX);
        page = 0;
        more = !!j.more && list.length < MAX;
        status = 'ok';
      })
      .catch(() => {});
  });

  // first page: only once the row comes near the viewport
  $effect(() => {
    if (items || !root) return;
    dead = false;
    const io = new IntersectionObserver(
      (es) => {
        if (!es.some((e) => e.isIntersecting)) return;
        io.disconnect();
        if (status === 'idle') status = 'load';
        next();
      },
      { rootMargin: '800px' },
    );
    io.observe(root);
    return () => {
      io.disconnect();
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
  const onScroll = () => {
    box = null; // the lifted tile moved: tilt re-reads its rect on the next frame
    raf || (raf = requestAnimationFrame(edges));
  };
  function page1(dir) {
    const s = scroller;
    const t = s?.querySelector('.t');
    if (!t) return;
    const step = t.offsetWidth + parseFloat(getComputedStyle(s).columnGap || '0');
    s.scrollBy({ left: dir * Math.max(1, Math.floor(s.clientWidth / step)) * step, behavior: 'smooth' });
  }

  // ---------- hover lift (delegated) ----------
  // Lift itself is CSS (:hover / :focus-visible). JS only picks the scale origin so a tile at the row's
  // left / right edge grows inward (never cut by the scroller clip), and adds a small pointer tilt
  // (fine pointer, motion allowed): rect cached on enter, one CSS var write per animation frame.
  const mq = (q) => (typeof matchMedia === 'function' ? matchMedia(q) : null);
  const fine = mq('(hover: hover) and (pointer: fine)');
  const calm = mq('(prefers-reduced-motion: reduce)');
  const TILT = 4; // max degrees
  let lit = null; // .art of the tile under the pointer
  let box = null; // its rect (cached; dropped on row scroll)
  let px = 0,
    py = 0,
    traf = 0;
  function artAt(e) {
    const t = e.target.closest?.('a.t');
    return t && scroller?.contains(t) ? t.querySelector('.art') : null;
  }
  function aim(a) {
    const r = a.getBoundingClientRect();
    const s = scroller.getBoundingClientRect();
    const o = r.left - s.left < 12 ? 'left center' : s.right - r.right < 12 ? 'right center' : '';
    if (a.style.transformOrigin !== o) a.style.transformOrigin = o;
    return r;
  }
  function untilt() {
    if (lit) {
      lit.style.removeProperty('--rx');
      lit.style.removeProperty('--ry');
    }
    lit = box = null;
  }
  function over(e) {
    const a = artAt(e);
    if (a === lit) return;
    untilt();
    if (!a) return;
    const r = aim(a);
    if (e.pointerType === 'mouse' && fine?.matches && !calm?.matches) {
      lit = a;
      box = r;
    }
  }
  function tilt() {
    traf = 0;
    const a = lit;
    if (!a) return;
    const r = box || (box = a.getBoundingClientRect());
    if (!r.width || !r.height) return;
    const x = Math.max(0, Math.min(1, (px - r.left) / r.width));
    const y = Math.max(0, Math.min(1, (py - r.top) / r.height));
    a.style.setProperty('--ry', `${((x - 0.5) * 2 * TILT).toFixed(2)}deg`);
    a.style.setProperty('--rx', `${((0.5 - y) * 2 * TILT).toFixed(2)}deg`);
  }
  function move(e) {
    if (!lit) return;
    px = e.clientX;
    py = e.clientY;
    traf || (traf = requestAnimationFrame(tilt));
  }
  function out() {
    cancelAnimationFrame(traf);
    traf = 0;
    untilt();
  }
  function focusIn(e) {
    const a = artAt(e);
    if (a) aim(a);
  }
  $effect(() => () => cancelAnimationFrame(traf));
</script>

{#snippet badges(c, k)}
  {@const r = rankOf(c, k)}
  {#if r && r <= 10 && !rank}<span class="top" aria-label={`Top 10, number ${r}`}>TOP<b>10</b></span>{/if}
  {#if c.tag}<span class="tag">{c.tag}</span>{/if}
  {#if c.prog != null}<div class="pbar" aria-hidden="true"><div style:transform={`scaleX(${c.prog})`}></div></div>{/if}
{/snippet}

{#snippet tile(c, k)}
  {@const src = c.backdrop || c.poster}
  <a class="t" href={hrefOf(c)} onclick={c.onclick} data-i={k} aria-label={c.meta ? `${c.name || 'Untitled'}, ${c.meta}` : c.name || 'Untitled'}>
    <div class="art" class:noart={!src} class:poster={!c.backdrop}>
      <span class="ph" aria-hidden="true">{c.name || 'Untitled'}</span>
      {#if src}
        <img {src} alt="" loading="lazy" decoding="async" onerror={hide} />
        <span class="nm" aria-hidden="true">{c.name || ''}</span>
      {/if}
      {@render badges(c, k)}
    </div>
    {#if c.meta}<span class="cap" aria-hidden="true">{c.meta}</span>{/if}
  </a>
{/snippet}

<div class="shelf" class:compact class:rank class:grid class:gone={isVoid && hideEmpty} class:shelf-void={isVoid && !hideEmpty} bind:this={root}>
  {#if isVoid}
    {#if !hideEmpty}<p class="none">{status === 'err' ? 'Could not load this row.' : empty}</p>{/if}
  {:else}
    {#if hasHead}
      <div class="hd">
        <h3>{head || ' '}</h3>
        {#if all && tiles.length}<a class="all" href={all}>View all</a>{/if}
      </div>
    {/if}
    <!-- svelte-ignore a11y_no_static_element_interactions (arrow state refresh on hover) -->
    <div class="wrap" onpointerenter={edges}>
      <!-- svelte-ignore a11y_no_static_element_interactions (hover lift only; tiles are links) -->
      <div
        class="scroller"
        bind:this={scroller}
        style:padding-top={virtual && win.pt ? `${win.pt + 2}px` : null}
        style:padding-bottom={virtual && win.pb ? `${win.pb + 2}px` : null}
        onscroll={onScroll}
        onpointerover={over}
        onpointermove={move}
        onpointerleave={out}
        onfocusin={focusIn}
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
              <a class="t" href={hrefOf(c)} onclick={c.onclick} data-i={k} aria-label={`${k + 1}. ${c.name || 'Untitled'}`}>
                <span class="num" aria-hidden="true">{k + 1}</span>
                <div class="art post">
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
        <button type="button" class="nav l" class:on={canL} tabindex="-1" aria-label="Scroll row left" onclick={() => page1(-1)}>
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M15 5l-7 7 7 7" /></svg>
        </button>
        <button type="button" class="nav r" class:on={canR} tabindex="-1" aria-label="Scroll row right" onclick={() => page1(1)}>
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
    --badge: #e50914;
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
  /* Apple TV style lift: GPU transform + one shadow, no popout, no delay, nothing else moves */
  .art {
    transition:
      transform 0.18s cubic-bezier(0.2, 0.7, 0.2, 1),
      box-shadow 0.18s ease;
  }
  @media (hover: hover) and (pointer: fine) {
    a.t:hover .art {
      z-index: 1;
      transform: perspective(900px) rotateX(var(--rx, 0deg)) rotateY(var(--ry, 0deg)) translateY(-4px) scale(1.05);
      box-shadow: 0 8px 16px -4px rgb(0 0 0 / 0.55);
    }
  }
  a.t:focus-visible .art {
    z-index: 1;
    transform: translateY(-4px) scale(1.05);
    box-shadow:
      0 0 0 2px var(--accent),
      0 8px 16px -4px rgb(0 0 0 / 0.55);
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
  .tag {
    position: absolute;
    left: 10px;
    bottom: 6px;
    z-index: 1;
    padding: 1px 6px;
    border-radius: 3px 3px 0 0;
    background: var(--badge);
    color: #fff;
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
    color: #fff;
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
    .nav svg,
    .art {
      transition: none;
    }
    a.t:hover .art,
    a.t:focus-visible .art {
      transform: none !important;
    }
  }
</style>
