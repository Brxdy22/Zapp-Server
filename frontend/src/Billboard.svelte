<script>
  // Netflix-style billboard for the Dashboard Catalog tab. slides: [{key, eyebrow, name, sub, meta, overview,
  // backdrop, poster, prog: {f, left} | null, primary: {label, kind, id} | {label, href}, info}] (built by
  // DashCatalog). Crossfade by opacity only. Auto-advance every ADVANCE ms, paused on hover, keyboard focus,
  // the pause button, a hidden tab and prefers-reduced-motion. Only the current slide and the next one get
  // an <img> (the next one preloads while the current shows); the others render text only until reached.
  import { play } from './vod.svelte.js';

  let { slides = [] } = $props();
  const ADVANCE = 8000;

  let curKey = $state(null);
  const n = $derived(slides.length);
  const i = $derived(Math.max(0, slides.findIndex((s) => s.key === curKey)));
  let hover = $state(false);
  let focus = $state(false);
  let stopped = $state(false); // pause button
  let hidden = $state(typeof document !== 'undefined' && document.hidden);
  let reduced = $state(false);
  const auto = $derived(n > 1 && !reduced && !stopped);
  const running = $derived(auto && !hover && !focus && !hidden);
  // slides whose image may load: seen ones stay (cached, no refetch), plus the next one
  let warm = $state(new Set());

  const go = (k) => {
    if (!n) return;
    curKey = slides[((k % n) + n) % n].key;
  };
  const next = () => go(i + 1);
  const prev = () => go(i - 1);

  $effect(() => {
    if (!n) return;
    const a = slides[i]?.key;
    const b = slides[(i + 1) % n]?.key;
    if (!warm.has(a) || !warm.has(b)) warm = new Set([...warm, a, b]);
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
    };
  });

  // one timer per shown slide; restarts after any manual move
  $effect(() => {
    if (!running) return;
    void i;
    const t = setTimeout(next, ADVANCE);
    return () => clearTimeout(t);
  });

  function key(e) {
    if (e.target.closest('a,button') && !e.target.closest('.nav')) return; // links/buttons keep their keys
    if (e.key === 'ArrowRight') next();
    else if (e.key === 'ArrowLeft') prev();
    else return;
    e.preventDefault();
  }
  const onPlay = (e, p) => {
    if (!p.kind || e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey) return;
    e.preventDefault();
    play(p.kind, p.id);
  };
  const hide = (e) => (e.currentTarget.style.visibility = 'hidden');
</script>

{#if n}
  <!-- svelte-ignore a11y_no_noninteractive_element_interactions (arrow keys move slides; buttons do too) -->
  <div
    class="bb"
    role="region"
    aria-roledescription="carousel"
    aria-label="Spotlight"
    tabindex="-1"
    onpointerenter={() => (hover = true)}
    onpointerleave={() => (hover = false)}
    onfocusin={() => (focus = true)}
    onfocusout={(e) => !e.currentTarget.contains(e.relatedTarget) && (focus = false)}
    onkeydown={key}
  >
    <div class="slides" aria-live={running ? 'off' : 'polite'}>
      {#each slides as s, k (s.key)}
        {@const on = k === i}
        <div
          class="slide"
          class:on
          role="group"
          aria-roledescription="slide"
          aria-label={`${k + 1} of ${n}: ${s.name}`}
          aria-hidden={!on}
          inert={!on}
        >
          {#if warm.has(s.key)}
            {#if s.backdrop}
              <img class="bd" src={s.backdrop} alt="" decoding="async" fetchpriority={on ? 'high' : 'low'} onerror={hide} />
            {:else if s.poster}
              <img class="bd soft" src={s.poster} alt="" decoding="async" onerror={hide} />
            {/if}
          {/if}
          <div class="shade"></div>
          <div class="txt">
            <div class="eyebrow">{s.eyebrow}</div>
            <h3>{s.name}</h3>
            {#if s.sub}<p class="sub">{s.sub}</p>{/if}
            {#if s.meta}<p class="meta">{s.meta}</p>{/if}
            {#if s.overview}<p class="ov">{s.overview}</p>{/if}
            {#if s.prog}
              <div class="prog" role="progressbar" aria-label="Watched" aria-valuemin="0" aria-valuemax="100" aria-valuenow={Math.round(s.prog.f * 100)}>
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
              {#if s.info}<a class="cta ghost" href={s.info}>More info</a>{/if}
            </div>
          </div>
        </div>
      {/each}
    </div>

    {#if n > 1}
      <div class="nav">
        <button type="button" class="arrow" aria-label="Previous slide" onclick={prev}>
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M15 5l-7 7 7 7" /></svg>
        </button>
        <div class="dots">
          {#each slides as s, k (s.key)}
            <button
              type="button"
              class="dot"
              class:on={k === i}
              aria-label={`Slide ${k + 1}: ${s.name}`}
              aria-current={k === i ? 'true' : undefined}
              onclick={() => go(k)}
            ></button>
          {/each}
        </div>
        {#if !reduced}
          <button
            type="button"
            class="arrow"
            aria-label={stopped ? 'Start rotation' : 'Pause rotation'}
            title={stopped ? 'Start rotation' : 'Pause rotation'}
            onclick={() => (stopped = !stopped)}
          >
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d={stopped ? 'M8 5l11 7-11 7z' : 'M8 5h3v14H8zM13 5h3v14h-3z'} class="fill" /></svg>
          </button>
        {/if}
        <button type="button" class="arrow" aria-label="Next slide" onclick={next}>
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
    aspect-ratio: 21 / 8;
    min-height: 300px;
    max-height: 520px;
    width: 100%;
    overflow: hidden;
    background: var(--surface);
    contain: layout paint;
  }
  .slide {
    position: absolute;
    inset: 0;
    opacity: 0;
    transition: opacity 0.6s ease;
    pointer-events: none;
  }
  .slide.on {
    opacity: 1;
    pointer-events: auto;
  }
  @media (prefers-reduced-motion: reduce) {
    .slide {
      transition: none;
    }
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
  .shade {
    position: absolute;
    inset: 0;
    background:
      linear-gradient(90deg, var(--surface) 0%, color-mix(in srgb, var(--surface) 85%, transparent) 34%, color-mix(in srgb, var(--surface) 25%, transparent) 70%, transparent 100%),
      linear-gradient(0deg, var(--surface) 0%, transparent 50%);
  }
  .txt {
    position: absolute;
    left: 0;
    bottom: 0;
    width: min(100%, 620px);
    box-sizing: border-box;
    padding: 24px 28px 52px;
  }
  .eyebrow {
    font-size: 12px;
    font-weight: 600;
    letter-spacing: 0.06em;
    text-transform: uppercase;
    color: var(--accent);
  }
  h3 {
    margin: 6px 0 4px;
    font-size: clamp(24px, 3.6vw, 40px);
    line-height: 1.1;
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
    color: var(--muted);
  }
  .sub {
    color: var(--text);
    font-weight: 600;
  }
  .ov {
    margin: 8px 0 0;
    font-size: 14px;
    line-height: 1.45;
    display: -webkit-box;
    -webkit-line-clamp: 3;
    line-clamp: 3;
    -webkit-box-orient: vertical;
    overflow: hidden;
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
    gap: 6px;
    padding: 8px 18px;
    border-radius: 8px;
    background: var(--accent);
    color: var(--on-accent);
    font-weight: 650;
    text-decoration: none;
  }
  .cta svg {
    width: 16px;
    height: 16px;
    fill: currentColor;
  }
  .cta.ghost {
    background: color-mix(in srgb, var(--text) 14%, transparent);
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
    transition: transform 0.2s ease, background-color 0.2s ease;
  }
  .dot.on::after {
    background: var(--accent);
    transform: scale(1.3);
  }
  @media (max-width: 560px) {
    .slides {
      aspect-ratio: auto;
      height: 420px;
      min-height: 0;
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
