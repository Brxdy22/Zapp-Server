<script>
  // The one floating hover preview for the Catalog rows (state in preview.svelte.js). Grows out of the
  // hovered tile (compositor-only scale/opacity animation), art + title, Play / More info, meta, genres.
  // Closes on scroll, resize, Escape and route change. Mounted once, outside the boxes so none clips it.
  // Scroll fix: the card used to be position:fixed in <body>. The app scrolls an inner page element
  // (.dash), not the document, and a fixed box chains wheel/touch scroll to the (unscrollable) viewport,
  // so with the card open over a hovered tile the page would not scroll and the card never closed.
  // Now the card is position:absolute in a zero-height host inside the page scroller: the browser chains
  // the wheel natively to that scroller (compositor scroll, no JS), and the scroll then closes the card.
  import { PV, keep, leave, close } from './preview.svelte.js';
  import { play, lastEp } from './vod.svelte.js';
  import { LT, loadLater, toggleLater } from './later.svelte.js';
  import { LK, loadLiked, toggleLiked } from './liked.svelte.js';

  const KIND = { movie: 'Movie', series: 'Series', episode: 'Episode' };
  const cur = $derived(PV.cur);
  const c = $derived(cur?.c);
  const info = $derived(c ? (c.info ?? (c.kind === 'movie' || c.kind === 'series' ? `#/vod/${c.kind}/${c.id}` : c.href)) : null);
  const art = $derived(c ? c.backdrop || c.poster : null);
  // Watch later button: movies / series only; the saved set loads on the first preview opened
  const canLater = $derived(!!c && (c.kind === 'movie' || c.kind === 'series') && Number.isInteger(c.id));
  const later = $derived(canLater && LT.has(c.kind, c.id));
  const liked = $derived(canLater && LK.has(c.kind, c.id));
  $effect(() => {
    if (!canLater) return;
    loadLater();
    loadLiked();
  });
  let host; // zero-height positioned box the card is placed in (host-relative px)
  let sc; // its scroll container, looked up once
  function scrollParent(el) {
    for (let p = el.parentElement; p; p = p.parentElement) {
      const o = getComputedStyle(p).overflowY;
      if (o === 'auto' || o === 'scroll') return p;
    }
    return document.documentElement;
  }
  // two rect reads per open, nothing per frame; kept inside the host width so the scroller never
  // gains horizontal overflow
  const geo = $derived.by(() => {
    if (!cur || !host) return null;
    const { x, y, w, h } = cur.r;
    const o = host.getBoundingClientRect();
    const vt = (sc ??= scrollParent(host)).getBoundingClientRect().top;
    const W = Math.min(o.width, Math.max(300, Math.min(420, w * 1.5)));
    const AH = (W * 9) / 16;
    const cx = x - o.left + w / 2;
    const left = Math.max(0, Math.min(o.width - W, cx - W / 2));
    const top = Math.max(Math.max(vt, 0) + 8, y + h / 2 - AH / 2) - o.top;
    return { W, left, top, s: Math.min(1, w / W), ox: cx - left };
  });
  const meta = $derived(
    c ? [c.sub || KIND[c.kind] || '', c.rating ? `★ ${c.rating}` : '', c.year || ''].filter(Boolean) : [],
  );

  function doPlay(e) {
    e.preventDefault();
    const x = c;
    close();
    if (!x) return;
    if (x.play) return x.play();
    if (x.kind === 'movie') return play('movie', x.id);
    if (x.kind === 'series') {
      const le = lastEp(x.id);
      if (le?.e && !le.done) return play('episode', le.e);
    }
    if (info) location.hash = info;
  }

  $effect(() => {
    if (!cur) return;
    const off = () => close();
    const esc = (e) => e.key === 'Escape' && close();
    window.addEventListener('scroll', off, { capture: true, passive: true });
    window.addEventListener('resize', off, { passive: true });
    window.addEventListener('hashchange', off);
    window.addEventListener('keydown', esc);
    return () => {
      window.removeEventListener('scroll', off, { capture: true });
      window.removeEventListener('resize', off);
      window.removeEventListener('hashchange', off);
      window.removeEventListener('keydown', esc);
    };
  });
  $effect(() => close); // unmount: nothing left open
  const hide = (e) => (e.currentTarget.style.visibility = 'hidden');
</script>

<div class="pvh" bind:this={host}>
  {#if c && geo}
    {#key cur}
      <div
        class="pv"
        role="dialog"
        tabindex="-1"
        aria-label={c.name}
        style:left={`${geo.left}px`}
        style:top={`${geo.top}px`}
        style:width={`${geo.W}px`}
        style:--s={geo.s}
        style:--ox={`${geo.ox}px`}
        onpointerenter={keep}
        onpointerleave={() => leave(80)}
      >
        <a class="art" href={info || c.href} onclick={close} tabindex="-1">
          <span class="ph" aria-hidden="true">{c.name}</span>
          {#if art}<img src={art} alt="" decoding="async" onerror={hide} />{/if}
          <span class="shade" aria-hidden="true"></span>
          <span class="nm">{c.name}</span>
          {#if c.tag}<span class="tag">{c.tag}</span>{/if}
          {#if c.rank}<span class="top" aria-label={`Top 10, number ${c.rank}`}>TOP<b>10</b></span>{/if}
        </a>
        <div class="body">
          <div class="btns">
            <a class="rb play" href={c.href || info} onclick={doPlay} aria-label={`Play ${c.name}`} title="Play">
              <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M8 5l11 7-11 7z" /></svg>
            </a>
            {#if c.prog != null}
              <span class="prog" aria-hidden="true"><span style:transform={`scaleX(${c.prog})`}></span></span>
            {/if}
            {#if canLater}
              <button class="rb add" class:on={later} onclick={() => toggleLater(c.kind, c.id)} aria-pressed={later}
                aria-label={`Watch later: ${c.name}`} title={later ? 'Remove from Watch later' : 'Save to Watch later'}>
                {#if later}
                  <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7.5" /></svg>
                {:else}
                  <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 5v14M5 12h14" /></svg>
                {/if}
              </button>
              <button class="rb like" class:on={liked} onclick={() => toggleLiked(c.kind, c.id)} aria-pressed={liked}
                aria-label={`Like: ${c.name}`} title={liked ? 'Remove from Liked' : 'I like this'}>
                <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 10v10H3.5V10zM7 10l3.6-6.6a1.8 1.8 0 0 1 3.3 1.3L13 9.5h5.6a2 2 0 0 1 2 2.4l-1.3 6.4a2.2 2.2 0 0 1-2.1 1.7H7" /></svg>
              </button>
            {/if}
            {#if info}
              <a class="rb more" href={info} onclick={close} aria-label={`More info: ${c.name}`} title="More info">
                <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 9l6 6 6-6" /></svg>
              </a>
            {/if}
          </div>
          {#if meta.length}<p class="meta">{#each meta as m, k (k)}<span>{m}</span>{/each}</p>{/if}
          {#if c.genres?.length}<p class="gen">{c.genres.join(' • ')}</p>{/if}
        </div>
      </div>
    {/key}
  {/if}
</div>

<style>
  /* in-flow, zero height: containing block for the card, above the boxes painted after it */
  .pvh {
    position: relative;
    z-index: 60;
    height: 0;
  }
  .pv {
    position: absolute;
    box-sizing: border-box;
    border-radius: 8px;
    overflow: hidden;
    background: var(--panel);
    color: var(--text);
    box-shadow: 0 12px 36px rgb(0 0 0 / 0.5);
    transform-origin: var(--ox) 25%;
    animation: grow 0.18s ease-out both;
    will-change: transform;
  }
  @keyframes grow {
    from {
      transform: scale(var(--s));
      opacity: 0.4;
    }
  }
  .art {
    position: relative;
    display: block;
    aspect-ratio: 16 / 9;
    background: var(--hover);
    color: #fff;
    text-decoration: none;
  }
  .art img {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    object-fit: cover;
    object-position: center 25%;
  }
  .ph {
    position: absolute;
    inset: 0;
    display: grid;
    place-items: center;
    padding: 12px;
    text-align: center;
    font-size: 20px;
    font-weight: 700;
    color: var(--muted);
  }
  .shade {
    position: absolute;
    inset: 0;
    background: linear-gradient(0deg, rgb(0 0 0 / 0.7) 0%, transparent 55%);
  }
  .nm {
    position: absolute;
    left: 12px;
    right: 12px;
    bottom: 10px;
    font-size: 18px;
    font-weight: 800;
    line-height: 1.15;
    text-shadow: 0 1px 4px rgb(0 0 0 / 0.6);
    display: -webkit-box;
    -webkit-line-clamp: 2;
    line-clamp: 2;
    -webkit-box-orient: vertical;
    overflow: hidden;
  }
  .tag {
    position: absolute;
    top: 8px;
    right: 8px;
    padding: 2px 7px;
    border-radius: 3px;
    background: var(--badge, #e50914);
    color: #fff;
    font-size: 11px;
    font-weight: 700;
  }
  .top {
    position: absolute;
    top: 0;
    left: 8px;
    display: flex;
    flex-direction: column;
    align-items: center;
    padding: 2px 4px 3px;
    border-radius: 0 0 3px 3px;
    background: var(--badge, #e50914);
    color: #fff;
    font-size: 8px;
    font-weight: 800;
    line-height: 1;
  }
  .top b {
    font-size: 13px;
  }
  .body {
    padding: 10px 14px 14px;
  }
  .btns {
    display: flex;
    align-items: center;
    gap: 8px;
  }
  .rb {
    width: 34px;
    height: 34px;
    flex: none;
    display: grid;
    place-items: center;
    border-radius: 50%;
    border: 2px solid color-mix(in srgb, var(--text) 45%, transparent);
    color: var(--text);
  }
  .rb svg {
    width: 16px;
    height: 16px;
    fill: none;
    stroke: currentColor;
    stroke-width: 2.4;
    stroke-linecap: round;
    stroke-linejoin: round;
  }
  .rb.play {
    background: var(--text);
    border-color: var(--text);
    color: var(--panel);
  }
  .rb.play svg {
    fill: currentColor;
    stroke: none;
  }
  button.rb {
    padding: 0;
    font: inherit;
    background: none;
    cursor: pointer;
  }
  .rb.add.on,
  .rb.like.on {
    border-color: var(--text);
  }
  .rb.like svg {
    stroke-width: 2;
  }
  .rb.like.on svg {
    fill: currentColor;
  }
  .rb.more {
    margin-left: auto;
  }
  .rb:hover {
    border-color: var(--text);
  }
  .prog {
    flex: 1;
    height: 4px;
    border-radius: 2px;
    background: color-mix(in srgb, var(--text) 20%, transparent);
    overflow: hidden;
  }
  .prog > span {
    display: block;
    height: 100%;
    background: var(--badge, #e50914);
    transform-origin: left;
  }
  .meta {
    margin: 10px 0 0;
    display: flex;
    flex-wrap: wrap;
    gap: 4px 10px;
    font-size: 13px;
    color: var(--muted);
  }
  .meta span:first-child {
    color: var(--text);
  }
  .gen {
    margin: 6px 0 0;
    font-size: 13px;
    font-weight: 600;
  }
  @media (prefers-reduced-motion: reduce) {
    .pv {
      animation: none;
    }
  }
</style>
