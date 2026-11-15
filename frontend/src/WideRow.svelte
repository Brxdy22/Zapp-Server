<script>
  import { smooth } from './motion.js';
  // Dashboard Catalog tab: one row of wide landscape cards (Apple TV style), used by Continue watching and
  // Live TV. items: [{key, href, onclick?, img?, logo?, hue?, name, label?, pill?, live?, prog (0..1)|null,
  // more?(button), hold?(card)}]: more = a "more" button on the card (and right-click on it) opens its action menu;
  // hold = TV long press on the card (tvnav.js 'tvhold') opens a fuller one.
  // img: backdrop art (cover); logo: channel logo centred on a tinted ground (hue) when there is no img.
  // Static data (comes with the /api/playback poll), so no fetch here; images lazy, fixed 16:9 boxes (no
  // shift), the row skips layout/paint while off screen (content-visibility). Arrow keys move between
  // cards (D-pad); hover / focus lift shared with the other rows (lift.js).
  import { t } from './i18n.svelte.js';
  import { lift } from './lift.js';
  import { TV } from './tv.js';

  let { items = [], label = '' } = $props();
  let scroller = $state(null);
  let canL = $state(false);
  let canR = $state(false);
  let raf = 0;
  const hide = (e) => (e.currentTarget.style.visibility = 'hidden');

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
  $effect(() => () => cancelAnimationFrame(raf));
  function page(dir) {
    const s = scroller;
    const c = s?.querySelector('.w');
    if (!c) return;
    const step = c.offsetWidth + parseFloat(getComputedStyle(s).columnGap || '0');
    s.scrollBy({ left: dir * Math.max(1, Math.floor(s.clientWidth / step)) * step, behavior: smooth() });
  }
  // D-pad / arrow keys: previous / next card in the row (a card's more button in between)
  function key(e) {
    const d = e.key === 'ArrowRight' ? 1 : e.key === 'ArrowLeft' ? -1 : 0;
    const a = d && e.target.closest?.('.w, .more');
    if (!a) return;
    const all = [...scroller.querySelectorAll('.w, .more')];
    const n = all[all.indexOf(a) + d];
    if (!n) return;
    e.preventDefault();
    n.focus();
  }
</script>

{#if items.length}
  <!-- svelte-ignore a11y_no_static_element_interactions (arrow state refresh on hover) -->
  <div class="wrow" onpointerenter={edges}>
    <!-- svelte-ignore a11y_no_noninteractive_element_interactions (arrow keys move between the card links) -->
    <div class="sc" bind:this={scroller} onscroll={onScroll} onkeydown={key} role="group" aria-label={label || undefined} use:lift>
      {#each items as c (c.key)}
        <div class="wc">
        <a class="w lift" href={c.href} onclick={c.onclick} aria-label={[c.name, c.label].filter(Boolean).join(', ')}
          data-hold={TV && c.hold ? '' : undefined} ontvhold={c.hold ? (e) => c.hold(e.currentTarget) : undefined}
          oncontextmenu={c.more ? (e) => (e.preventDefault(), c.more(e.currentTarget.nextElementSibling)) : undefined}>
          <div class="art lift-art" class:logo={!c.img} class:tint={c.hue != null} style:--h={c.hue ?? null}>
            {#if c.img}
              <img src={c.img} alt="" loading="lazy" decoding="async" onerror={hide} />
            {:else if c.logo}
              <img class="lg" src={c.logo} alt="" loading="lazy" decoding="async" onerror={hide} />
            {:else}
              <span class="ph" aria-hidden="true">{c.name}</span>
            {/if}
            {#if c.pill}<span class="pill" class:live={c.live}>{c.pill}</span>{/if}
            <div class="txt" aria-hidden="true">
              <b>{c.name}</b>
              {#if c.label}<small>{c.label}</small>{/if}
            </div>
            {#if c.prog != null}<div class="pbar"><div style:transform={`scaleX(${c.prog})`}></div></div>{/if}
          </div>
        </a>
        {#if c.more}
          <button class="more" type="button" tabindex={TV ? -1 : undefined} aria-label={t('watch.more')} title={t('watch.more')} onclick={(e) => c.more(e.currentTarget)}>
            <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="5" cy="12" r="2" /><circle cx="12" cy="12" r="2" /><circle cx="19" cy="12" r="2" /></svg>
          </button>
        {/if}
        </div>
      {/each}
    </div>
    <button type="button" class="nav l" class:on={canL} tabindex="-1" aria-label={t('catalog.scrollL')} onclick={() => page(-1)}>
      <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M15 5l-7 7 7 7" /></svg>
    </button>
    <button type="button" class="nav r" class:on={canR} tabindex="-1" aria-label={t('catalog.scrollR')} onclick={() => page(1)}>
      <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 5l7 7-7 7" /></svg>
    </button>
  </div>
{/if}

<style>
  .wrow {
    position: relative;
    min-width: 0;
    container-type: inline-size;
    content-visibility: auto;
    contain-intrinsic-size: auto 200px;
    --gap: 12px;
  }
  .sc {
    --n: 1.25;
    display: flex;
    gap: var(--gap);
    overflow-x: auto;
    overscroll-behavior-x: contain;
    scroll-snap-type: x proximity;
    scroll-behavior: smooth;
    scrollbar-width: none;
    padding: 8px 0 14px; /* room for the lifted card inside the row clip */
  }
  .sc::-webkit-scrollbar {
    display: none;
  }
  @container (min-width: 520px) {
    .sc {
      --n: 2.2;
    }
  }
  @container (min-width: 900px) {
    .sc {
      --n: 3.2;
    }
  }
  @container (min-width: 1300px) {
    .sc {
      --n: 4.2;
    }
  }
  .wc {
    position: relative;
    flex: none;
    scroll-snap-align: start;
  }
  .w {
    display: block;
    width: calc((100cqw - var(--gap) * (var(--n) - 1)) / var(--n));
    color: #fff;
    text-decoration: none;
    outline: none;
  }
  .more {
    position: absolute;
    top: 8px;
    right: 8px;
    z-index: 2;
    width: 30px;
    height: 30px;
    display: grid;
    place-items: center;
    padding: 0;
    border: 0;
    border-radius: 50%;
    background: rgb(0 0 0 / 0.6);
    color: #fff;
    cursor: pointer;
    opacity: 0;
  }
  .wc:hover .more,
  .more:focus-visible,
  .w:focus-visible + .more,
  :global(html.tv) .more {
    opacity: 1;
  }
  .more:focus-visible {
    outline: 3px solid var(--accent);
    outline-offset: 1px;
  }
  .more svg {
    width: 18px;
    height: 18px;
    fill: currentColor;
  }
  @media (hover: none) {
    .more {
      opacity: 1;
    }
  }
  .art {
    position: relative;
    aspect-ratio: 16 / 9;
    border-radius: 10px;
    overflow: hidden;
    background: var(--hover);
  }
  .art img {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    max-width: none;
    object-fit: cover;
  }
  /* channel card: logo on a tinted ground (per channel hue, accent when none) */
  .art.logo {
    background: linear-gradient(135deg, var(--accent), color-mix(in srgb, var(--accent) 40%, #000));
  }
  .art.logo.tint {
    background:
      radial-gradient(120% 90% at 30% 20%, hsl(var(--h) 70% 45% / 0.95), transparent 70%),
      linear-gradient(135deg, hsl(var(--h) 60% 30%), hsl(calc(var(--h) + 40) 55% 18%));
  }
  .art img.lg {
    inset: 18% 25% 34%;
    width: 50%;
    height: 48%;
    object-fit: contain;
    filter: drop-shadow(0 2px 6px rgb(0 0 0 / 0.4));
  }
  .ph {
    position: absolute;
    inset: 0;
    display: grid;
    place-items: center;
    padding: 12px;
    text-align: center;
    font-weight: 800;
    font-size: 18px;
  }
  .art::after {
    content: '';
    position: absolute;
    inset: 40% 0 0;
    background: linear-gradient(0deg, rgb(0 0 0 / 0.75), transparent);
    pointer-events: none;
  }
  .txt {
    position: absolute;
    left: 12px;
    right: 12px;
    bottom: 12px;
    z-index: 1;
    display: flex;
    flex-direction: column;
    gap: 2px;
    text-shadow: 0 1px 3px rgb(0 0 0 / 0.6);
  }
  .txt b {
    font-size: clamp(14px, 1.4cqw, 18px);
    font-weight: 800;
    line-height: 1.15;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .txt small {
    font-size: 12px;
    font-weight: 600;
    opacity: 0.9;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .pill {
    position: absolute;
    top: 8px;
    left: 8px;
    z-index: 1;
    padding: 2px 7px;
    border-radius: 4px;
    font-size: 11px;
    font-weight: 700;
    background: rgb(255 255 255 / 0.9);
    color: #111;
  }
  .pill.live {
    background: var(--accent);
    color: var(--on-accent, #fff);
  }
  .pbar {
    position: absolute;
    left: 12px;
    right: 12px;
    bottom: 6px;
    z-index: 1;
    height: 3px;
    border-radius: 2px;
    background: rgb(255 255 255 / 0.3);
    overflow: hidden;
  }
  .pbar > div {
    height: 100%;
    background: #fff;
    transform-origin: left;
  }
  .art:has(.pbar) .txt {
    bottom: 16px;
  }
  .w:focus-visible .art {
    outline: 3px solid var(--accent);
    outline-offset: 2px;
  }
  /* row arrows: over the row edges, shown while hovering (never on touch) */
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
    border-radius: 10px 0 0 10px;
  }
  .nav.r {
    right: 0;
    border-radius: 0 10px 10px 0;
  }
  .wrow:hover .nav.on {
    opacity: 1;
    pointer-events: auto;
  }
  .nav svg {
    width: 26px;
    height: 26px;
    fill: none;
    stroke: currentColor;
    stroke-width: 2.6;
    stroke-linecap: round;
    stroke-linejoin: round;
  }
  @media (hover: none) {
    .nav {
      display: none;
    }
  }
  @media (prefers-reduced-motion: reduce) {
    .sc {
      scroll-behavior: auto;
    }
    .nav {
      transition: none;
    }
  }
</style>
