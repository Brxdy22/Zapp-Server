<script>
  // Netflix-style billboard for the Dashboard Catalog tab. slides: [{key, eyebrow, name, sub, meta, overview,
  // backdrop, poster, prog: {f, left} | null, primary: {label, kind, id} | {label, href}, alt: {label, kind, id,
  // start} | null (Play from start beside Resume), info}] (built by
  // DashCatalog, same array while the data is unchanged). Auto-advances every ADVANCE ms in an endless loop:
  // the current dot fills (CSS animation on transform) and its animationend moves on, so pausing is just
  // animation-play-state (mouse hover, keyboard focus inside, hidden tab, pause button) and resumes where
  // it stopped. Slides move sideways with the Web Animations API (transform only, ~600 ms); with
  // prefers-reduced-motion they swap instantly but still rotate (the pause button stops them).
  // Images: only the current slide and its two neighbours get an <img>; seen ones stay (cached).
  // Off screen (IntersectionObserver) the rotation pauses too, so many billboards on one page (service
  // boxes) cost nothing while scrolled away. label: the carousel's accessible name.
  // Optional per slide: wall (poster URLs: a tilted poster wall instead of the backdrop, Apple TV style),
  // links ([{label, href}]: plain ghost buttons). tv: Apple TV look (pager dots centred under the text,
  // arrows only on hover / keyboard focus).
  import { play } from './vod.svelte.js';
  import { t } from './i18n.svelte.js';
  import { tick } from 'svelte';
  import { TV } from './tv.js';
  import { bbStep } from './bbkeys.js';

  let { slides = [], label = null, tv = false } = $props();
  const ADVANCE = 7000;
  const SLIDE_MS = 600;

  let curKey = $state(null);
  const n = $derived(slides.length);
  const i = $derived(Math.max(0, slides.findIndex((s) => s.key === curKey)));
  let hover = $state(false);
  let focus = $state(false);
  let stopped = $state(false); // pause button
  let hidden = $state(typeof document !== 'undefined' && document.hidden);
  let inview = $state(false);
  let root = $state(null);
  let reduced = false; // read at move time only
  let cycle = $state(0); // restarts the dot fill on every move
  const running = $derived(n > 1 && !stopped && !hover && !focus && !hidden && inview);
  let warm = $state(new Set());
  // poster wall images come one frame after the first paint (text and buttons show first)
  let wallOn = $state(false);
  $effect(() => {
    const id = requestAnimationFrame(() => (wallOn = true));
    return () => cancelAnimationFrame(id);
  });
  const els = {}; // slide key -> element (not reactive)
  let anims = [];

  function go(k, dir) {
    if (n < 2) return;
    const from = slides[i];
    const to = slides[((k % n) + n) % n];
    cycle++;
    if (!to || to === from) return;
    curKey = to.key;
    for (const a of anims) a.cancel();
    anims = [];
    const ein = els[to.key];
    const eout = from && els[from.key];
    if (reduced || !ein || !eout || !ein.animate) return;
    const o = { duration: SLIDE_MS, easing: 'cubic-bezier(.4,0,.2,1)' };
    anims = [
      ein.animate([{ transform: `translate3d(${dir * 100}%,0,0)` }, { transform: 'translate3d(0,0,0)' }], o),
      eout.animate(
        [
          { transform: 'translate3d(0,0,0)', visibility: 'visible' },
          { transform: `translate3d(${-dir * 100}%,0,0)`, visibility: 'visible' },
        ],
        o,
      ),
    ];
  }
  const next = () => go(i + 1, 1);
  const prev = () => go(i - 1, -1);
  const jump = (k) => go(k, k >= i ? 1 : -1);

  // current and both neighbours may load their image
  $effect(() => {
    if (!n) return;
    const ks = [slides[i]?.key, slides[(i + 1) % n]?.key, slides[(i - 1 + n) % n]?.key];
    const w = warm;
    if (ks.some((x) => !w.has(x))) warm = new Set([...w, ...ks]);
  });

  $effect(() => {
    const mq = matchMedia('(prefers-reduced-motion: reduce)');
    const upd = () => (reduced = mq.matches);
    upd();
    mq.addEventListener('change', upd);
    const vis = () => (hidden = document.hidden);
    document.addEventListener('visibilitychange', vis);
    return () => {
      mq.removeEventListener('change', upd);
      document.removeEventListener('visibilitychange', vis);
      for (const a of anims) a.cancel();
    };
  });

  $effect(() => {
    if (!root) return;
    const io = new IntersectionObserver((es) => (inview = es[es.length - 1].isIntersecting));
    io.observe(root);
    return () => io.disconnect();
  });

  // TV: Left/Right walk the slide's buttons, past its first / last button they change the slide (focus lands
  // on the new slide's last / first button); Left on the first button of the first slide is left to tvnav
  // (rail). Up/Down are not handled here: they leave the billboard. The pager row is not a D-pad stop.
  function tvKey(e) {
    const r = e.key === 'ArrowRight' ? 1 : e.key === 'ArrowLeft' ? -1 : 0;
    const b = r && e.target.closest('.btns a');
    if (!b) return;
    const bs = [...b.parentElement.querySelectorAll('a')];
    const st = bbStep(r, bs.indexOf(b), bs.length, i, n);
    if (!st) return;
    e.preventDefault();
    go(i + r, r);
    tick().then(() => {
      const nb = els[slides[st.slide]?.key]?.querySelectorAll('.btns a');
      const el = nb?.length && nb[st.btn === 'first' ? 0 : nb.length - 1];
      if (!el) return;
      const f = window.zappTV?.focus;
      f ? f(el) : el.focus({ preventScroll: true });
    });
  }
  function key(e) {
    if (TV) return tvKey(e);
    if (e.target.closest('a,button') && !e.target.closest('.nav')) return; // links/buttons keep their keys
    if (e.key === 'ArrowRight') next();
    else if (e.key === 'ArrowLeft') prev();
    else return;
    e.preventDefault();
  }
  // keyboard focus pauses; a mouse click on a dot or arrow does not
  const focusIn = (e) => {
    focus = !!e.target.matches?.(':focus-visible');
  };
  const focusOut = (e) => {
    if (!e.currentTarget.contains(e.relatedTarget)) focus = false;
  };
  // touch swipe
  let sx = null,
    sy = 0;
  const down = (e) => {
    if (e.pointerType === 'mouse') return;
    sx = e.clientX;
    sy = e.clientY;
  };
  const up = (e) => {
    if (sx == null) return;
    const dx = e.clientX - sx,
      dy = e.clientY - sy;
    sx = null;
    if (Math.abs(dx) > 50 && Math.abs(dx) > Math.abs(dy) * 1.5) dx < 0 ? next() : prev();
  };
  const onPlay = (e, p) => {
    if (!p.kind || e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey) return;
    e.preventDefault();
    play(p.kind, p.id, !!p.start);
  };
  const hide = (e) => (e.currentTarget.style.visibility = 'hidden');
  function reg(el, k) {
    els[k] = el;
    return { destroy: () => els[k] === el && delete els[k] };
  }
</script>

{#if n}
  <!-- svelte-ignore a11y_no_noninteractive_element_interactions (arrow keys move slides; buttons do too) -->
  <div
    class="bb"
    class:tv
    bind:this={root}
    role="region"
    aria-roledescription="carousel"
    aria-label={label ?? t('catalog.box.spotlight')}
    tabindex="-1"
    onpointerenter={(e) => e.pointerType === 'mouse' && (hover = true)}
    onpointerleave={() => (hover = false)}
    onfocusin={focusIn}
    onfocusout={focusOut}
    onkeydown={key}
    onpointerdown={down}
    onpointerup={up}
    onpointercancel={() => (sx = null)}
  >
    <div class="slides" aria-live={running ? 'off' : 'polite'}>
      {#each slides as s, k (s.key)}
        {@const on = k === i}
        <div
          class="slide"
          use:reg={s.key}
          class:on
          role="group"
          aria-roledescription="slide"
          aria-label={t('catalog.bb.slideOf', { k: k + 1, n, name: s.name })}
          aria-hidden={!on}
          inert={!on}
        >
          {#if s.wall?.length}
            <div class="wall" aria-hidden="true">
              {#each s.wall as src, j (j)}
                <div class="wp">{#if wallOn}<img {src} alt="" loading={j < 14 ? 'eager' : 'lazy'} decoding="async" fetchpriority="low" onerror={hide} />{/if}</div>
              {/each}
            </div>
          {:else if warm.has(s.key)}
            {#if s.backdrop}
              <img class="bd" src={s.backdrop} alt="" decoding="async" fetchpriority={on ? 'high' : 'low'} onerror={hide} />
            {:else if s.poster}
              <img class="bd soft" src={s.poster} alt="" decoding="async" onerror={hide} />
            {/if}
          {/if}
          <div class="shade"></div>
          <div class="txt">
            <div class="eyebrow">{s.eyebrow}</div>
            <h2>{s.name}</h2>
            {#if s.sub}<p class="sub">{s.sub}</p>{/if}
            {#if s.meta?.length}<p class="meta">{#each s.meta as m, j (j)}<span>{m}</span>{/each}</p>{/if}
            {#if s.overview}<p class="ov">{s.overview}</p>{/if}
            {#if s.prog}
              <div class="prog" role="progressbar" aria-label={t('catalog.bb.watched')} aria-valuemin="0" aria-valuemax="100" aria-valuenow={Math.round(s.prog.f * 100)}>
                <div style:transform={`scaleX(${s.prog.f})`}></div>
              </div>
              <p class="left">{s.prog.left}</p>
            {/if}
            <div class="btns">
              {#if s.primary}
                <a class="cta" href={s.primary.href} onclick={(e) => onPlay(e, s.primary)}>
                  <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 5l12 7-12 7z" /></svg>{s.primary.label}
                </a>
              {/if}
              {#if s.alt}
                <a class="cta ghost" href={s.alt.href} onclick={(e) => onPlay(e, s.alt)}>
                  <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 5h2.5v14H5zM19 5L9 12l10 7z" /></svg>{s.alt.label}
                </a>
              {/if}
              {#each s.links || [] as l (l.href)}
                <a class="cta ghost" href={l.href}>{l.label}</a>
              {/each}
              {#if s.info}
                <a class="cta ghost" href={s.info}>
                  <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2a10 10 0 100 20 10 10 0 000-20zm1 15h-2v-6h2zm0-8h-2V7h2z" /></svg>{t('catalog.bb.info')}
                </a>
              {/if}
            </div>
          </div>
          {#if s.chips?.length}
            <div class="chips">{#each s.chips as ch (ch)}<span class="chip">{ch}</span>{/each}</div>
          {/if}
        </div>
      {/each}
    </div>

    {#if n > 1}
      <div class="nav">
        <button type="button" class="arrow" tabindex={TV ? -1 : undefined} aria-label={t('catalog.bb.prev')} onclick={prev}>
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M15 5l-7 7 7 7" /></svg>
        </button>
        <div class="dots">
          {#each slides as s, k (s.key)}
            <button
              type="button"
              class="dot"
              tabindex={TV ? -1 : undefined}
              class:on={k === i}
              aria-label={t('catalog.bb.slide', { k: k + 1, name: s.name })}
              aria-current={k === i ? 'true' : undefined}
              onclick={() => jump(k)}
            >
              {#if k === i}
                {#key cycle}
                  <span class="fillbar" class:run={running} style:animation-duration={`${ADVANCE}ms`} onanimationend={(e) => e.target === e.currentTarget && next()}></span>
                {/key}
              {/if}
            </button>
          {/each}
        </div>
        <button
            type="button"
            class="arrow"
            tabindex={TV ? -1 : undefined}
            aria-label={stopped ? t('catalog.bb.start') : t('catalog.bb.pause')}
            title={stopped ? t('catalog.bb.start') : t('catalog.bb.pause')}
            onclick={() => (stopped = !stopped)}
          >
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d={stopped ? 'M8 5l11 7-11 7z' : 'M8 5h3v14H8zM13 5h3v14h-3z'} class="fill" /></svg>
        </button>
        <button type="button" class="arrow" tabindex={TV ? -1 : undefined} aria-label={t('catalog.bb.next')} onclick={next}>
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 5l7 7-7 7" /></svg>
        </button>
      </div>
    {/if}
  </div>
{/if}

<style>
  .bb {
    position: relative;
    outline: none;
  }
  /* fixed aspect box: no layout shift while images arrive or slides change */
  .slides {
    position: relative;
    aspect-ratio: 16 / 7;
    min-height: 320px;
    max-height: 620px;
    width: 100%;
    overflow: hidden;
    border-radius: 14px;
    background: var(--surface);
    contain: layout paint;
    touch-action: pan-y;
  }
  .slide {
    position: absolute;
    inset: 0;
    visibility: hidden;
    pointer-events: none;
    backface-visibility: hidden;
  }
  .slide.on {
    visibility: visible;
    pointer-events: auto;
  }
  .bd {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    max-width: none;
    object-fit: cover;
    object-position: center 25%;
  }
  .bd.soft {
    object-position: center 30%;
    opacity: 0.35;
  }
  /* readable text in both themes: the page surface fades in from the left and the bottom */
  .shade {
    position: absolute;
    inset: 0;
    background:
      linear-gradient(90deg, color-mix(in srgb, var(--surface) 92%, transparent) 0%, color-mix(in srgb, var(--surface) 60%, transparent) 30%, transparent 62%),
      linear-gradient(0deg, color-mix(in srgb, var(--surface) 80%, transparent) 0%, transparent 38%);
  }
  .txt {
    position: absolute;
    left: 0;
    bottom: 0;
    width: min(100%, 640px);
    box-sizing: border-box;
    padding: 24px clamp(18px, 3vw, 40px) clamp(48px, 7%, 64px);
  }
  .eyebrow {
    font-size: 12px;
    font-weight: 700;
    letter-spacing: 0.08em;
    text-transform: uppercase;
    color: var(--muted);
  }
  h2 {
    margin: 6px 0 10px;
    font-size: clamp(28px, 4.4vw, 60px);
    font-weight: 800;
    letter-spacing: -0.01em;
    line-height: 1.02;
    overflow-wrap: anywhere;
    display: -webkit-box;
    -webkit-line-clamp: 2;
    line-clamp: 2;
    -webkit-box-orient: vertical;
    overflow: hidden;
  }
  .sub,
  .meta {
    margin: 0 0 4px;
    font-size: 14px;
  }
  .meta {
    display: flex;
    flex-wrap: wrap;
    font-weight: 600;
  }
  .meta span + span::before {
    content: '•';
    margin: 0 7px;
    color: var(--muted);
  }
  .sub {
    color: var(--text);
    font-weight: 600;
  }
  .ov {
    margin: 10px 0 0;
    font-size: clamp(14px, 1.2vw, 17px);
    line-height: 1.4;
    display: -webkit-box;
    -webkit-line-clamp: 3;
    line-clamp: 3;
    -webkit-box-orient: vertical;
    overflow: hidden;
  }
  .chips {
    position: absolute;
    right: 14px;
    bottom: 52px;
    display: flex;
    flex-wrap: wrap;
    justify-content: flex-end;
    gap: 6px;
    max-width: 45%;
    z-index: 1;
  }
  .chip {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 4px 10px;
    border-radius: 4px;
    font-size: 12px;
    font-weight: 600;
    color: #fff;
    background: rgb(0 0 0 / 0.55);
    white-space: nowrap;
  }
  .chip::before {
    content: '';
    width: 8px;
    height: 8px;
    border-radius: 2px;
    background: var(--accent);
  }
  .prog {
    height: 4px;
    margin-top: 12px;
    max-width: 320px;
    border-radius: 2px;
    background: color-mix(in srgb, var(--text) 18%, transparent);
    overflow: hidden;
  }
  .prog > div {
    height: 100%;
    background: var(--accent);
    transform-origin: left;
  }
  .left {
    margin: 4px 0 0;
    font-size: 12px;
    color: var(--muted);
  }
  .btns {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    margin-top: 16px;
  }
  .cta {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    padding: 9px 22px;
    border-radius: 6px;
    background: var(--text);
    color: var(--surface);
    font-size: 16px;
    font-weight: 700;
    text-decoration: none;
  }
  .cta svg {
    width: 20px;
    height: 20px;
    fill: currentColor;
  }
  .cta.ghost {
    background: color-mix(in srgb, var(--muted) 40%, transparent);
    color: var(--text);
  }
  .cta:hover {
    filter: brightness(1.08);
  }
  .cta:focus-visible,
  .arrow:focus-visible,
  .dot:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 2px;
  }
  .nav {
    position: absolute;
    right: 12px;
    bottom: 12px;
    display: flex;
    align-items: center;
    gap: 6px;
    z-index: 1;
  }
  .arrow {
    width: 30px;
    height: 30px;
    display: grid;
    place-items: center;
    padding: 0;
    border-radius: 50%;
    border: 1px solid var(--border);
    background: color-mix(in srgb, var(--surface) 80%, transparent);
    color: var(--text);
    cursor: pointer;
  }
  .arrow svg {
    width: 16px;
    height: 16px;
    fill: none;
    stroke: currentColor;
    stroke-width: 2.2;
    stroke-linecap: round;
    stroke-linejoin: round;
  }
  .arrow svg .fill {
    fill: currentColor;
    stroke: none;
  }
  .dots {
    display: flex;
    gap: 2px;
    max-width: 50vw;
    overflow: hidden;
  }
  .dot {
    width: 18px;
    height: 18px;
    padding: 0;
    border: 0;
    background: none;
    cursor: pointer;
    position: relative;
  }
  .dot::after {
    content: '';
    position: absolute;
    left: 5px;
    top: 5px;
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: color-mix(in srgb, var(--text) 35%, transparent);
    transition: background-color 0.2s ease;
  }
  .dot.on {
    width: 30px;
  }
  .dot.on::after {
    width: 20px;
    border-radius: 4px;
    background: color-mix(in srgb, var(--text) 35%, transparent);
  }
  /* time to the next slide: fills the current dot, its end moves on */
  .fillbar {
    position: absolute;
    left: 5px;
    top: 5px;
    width: 20px;
    height: 8px;
    border-radius: 4px;
    background: var(--accent);
    transform: scaleX(0);
    transform-origin: left;
    z-index: 1;
    animation: fill 7s linear forwards;
    animation-play-state: paused;
  }
  .fillbar.run {
    animation-play-state: running;
  }
  @keyframes fill {
    to {
      transform: scaleX(1);
    }
  }
  /* poster wall: a rotated grid of posters filling the slide (fixed box, no layout shift) */
  .wall {
    position: absolute;
    inset: -22% -12%;
    display: grid;
    grid-template-columns: repeat(10, 1fr);
    gap: clamp(6px, 0.9vw, 14px);
    align-content: center;
    transform: rotate(-8deg) translateZ(0);
    pointer-events: none;
  }
  .wp {
    aspect-ratio: 2 / 3;
    border-radius: 8px;
    overflow: hidden;
    background: color-mix(in srgb, var(--text) 10%, var(--surface));
    box-shadow: 0 6px 18px rgb(0 0 0 / 0.35);
  }
  .wp img {
    width: 100%;
    height: 100%;
    max-width: none;
    object-fit: cover;
  }
  .slide:has(.wall) .shade {
    background:
      linear-gradient(90deg, color-mix(in srgb, var(--surface) 90%, transparent) 0%, color-mix(in srgb, var(--surface) 45%, transparent) 40%, transparent 75%),
      linear-gradient(0deg, color-mix(in srgb, var(--surface) 92%, transparent) 0%, transparent 55%);
  }
  /* Apple TV look: pager dots centred at the bottom, arrows show on hover / keyboard focus */
  .tv .slides {
    border-radius: 16px;
  }
  .tv .nav {
    left: 12px;
    justify-content: center;
  }
  .tv .dots {
    max-width: none;
    margin: 0 auto;
  }
  .tv .arrow {
    opacity: 0;
    transition: opacity 0.15s ease;
  }
  .tv:hover .arrow,
  .tv:focus-within .arrow {
    opacity: 1;
  }
  @media (hover: none) {
    .tv .arrow {
      opacity: 1;
    }
  }
  @media (prefers-reduced-motion: reduce) {
    .tv .arrow {
      transition: none;
    }
  }
  /* TV device (1280 x 720 layout px): the 16:7 box was ~70% of the screen and hid the first row. Cap it near
     45% so Continue watching peeks; text a size down so it fits the shorter box. Fixed px: the TV layout is
     always 1280 wide (--tvzoom), and vh units behave differently on the old zoom model (Fire TV WV 118). */
  :global(html.tv) .slides {
    min-height: 0;
    max-height: 330px;
  }
  :global(html.tv) h2 {
    font-size: 40px;
    -webkit-line-clamp: 1;
    line-clamp: 1;
    overflow-wrap: normal;
    white-space: nowrap;
    text-overflow: ellipsis;
    display: block;
  }
  :global(html.tv) .ov {
    -webkit-line-clamp: 2;
    line-clamp: 2;
  }
  :global(html.tv) .txt {
    padding-bottom: 44px;
  }
  :global(html.tv) .chips {
    bottom: 40px;
  }
  @media (max-width: 560px) {
    .wall {
      grid-template-columns: repeat(6, 1fr);
      inset: -30% -25%;
    }
    .slides {
      aspect-ratio: auto;
      height: 420px;
      min-height: 0;
    }
    .chips {
      display: none;
    }
    .txt {
      padding: 16px 16px 56px;
    }
    .nav {
      left: 12px;
      right: 12px;
      justify-content: space-between;
    }
    .dots {
      max-width: none;
      flex: 1;
      justify-content: center;
    }
  }
</style>
