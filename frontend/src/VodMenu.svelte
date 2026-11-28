<script>
  // Movies/Series Refine menu (own lazy chunk, loaded on first open): SORT BY radio list with a check
  // mark, then Minimum rating and Watch status submenus. Fixed coords from the anchor pill, so no
  // overflow container clips it (the grid scrolls inside .vod). Flyout submenus beside the menu when
  // there is room, else they open inline (phones). Arrows/Home/End move, Enter/Space/Right open or
  // pick, Left/Esc back out, Esc closes and gives focus back to the pill. Picks go out via onset.
  import { onMount, tick } from 'svelte';
  import { t } from './i18n.svelte.js';
  import { menuSorts, RATINGS, WATCH, menuMove, placeBox, placeSide } from './vodfilter.js';
  import { zoom, unzoom, TV } from './tv.js';

  let { anchor, sort, r, ws, idx = true, hasQ = false, onset, onclose, onsaverow = null } = $props();

  let menu = $state();
  let subEl = $state();
  let pos = $state(null);
  let sub = $state(''); // '' | 'r' | 'ws'
  let side = $state(null); // flyout coords, null = inline
  let rows = {};

  const W = 272;
  const SW = 220;
  const rLabel = (v) => (v ? t('vodfilter.rating.min', { n: v }) : t('vodfilter.rating.any'));
  const wLabel = (v) => t(`vodfilter.watch.${v || 'all'}`);

  function place() {
    if (!anchor) return;
    const z = zoom(); // TV scale: style px = screen px / zoom
    pos = placeBox(unzoom(anchor.getBoundingClientRect(), z), W, 420, innerWidth / z, innerHeight / z);
    if (sub) side = sideOf(sub);
  }
  const sideOf = (k) =>
    menu && rows[k] ? placeSide(unzoom(menu.getBoundingClientRect()), unzoom(rows[k].getBoundingClientRect()), SW, innerWidth / zoom(), innerHeight / zoom()) : null;

  onMount(() => {
    place();
    tick().then(() => (menu?.querySelector('[aria-checked="true"]') || items(menu)[0])?.focus());
    const close = (e) => !menu?.contains(e.target) && !subEl?.contains(e.target) && onclose(false);
    addEventListener('scroll', close, true); // fixed box would drift from its pill
    return () => removeEventListener('scroll', close, true);
  });

  const items = (el) => (el ? [...el.querySelectorAll(':scope [role^="menuitem"]:not(:disabled)')] : []);
  const mainItems = () => items(menu).filter((x) => !x.closest('.sub'));

  async function openSub(k) {
    if (sub === k) return focusSub();
    sub = k;
    side = sideOf(k);
    await tick();
    focusSub();
  }
  function focusSub() {
    (subEl?.querySelector('[aria-checked="true"]') || items(subEl)[0])?.focus();
  }
  function closeSub() {
    const k = sub;
    sub = '';
    rows[k]?.focus();
  }

  function key(e) {
    e.stopPropagation(); // arrows/Space here do not reach the page (player keys, grid)
    const inSub = !!subEl?.contains(document.activeElement);
    if (e.key === 'Escape') {
      e.preventDefault();
      if (inSub) closeSub();
      else onclose(true);
      return;
    }
    if (e.key === 'Tab') return onclose(false);
    if (e.key === 'ArrowLeft' && inSub) {
      e.preventDefault();
      return closeSub();
    }
    const k = document.activeElement?.dataset?.sub;
    if (k && (e.key === 'ArrowRight' || e.key === 'Enter' || e.key === ' ')) {
      e.preventDefault();
      return openSub(k);
    }
    const els = inSub ? items(subEl) : mainItems();
    const j = menuMove(e.key, els.indexOf(document.activeElement), els.length);
    // TV: a remote arrow the menu has no job for stays in it (no page scroll, which would close it)
    if (j < 0) return TV && e.key.startsWith('Arrow') && e.preventDefault();
    e.preventDefault();
    els[j].focus();
  }

  function pick(field, v) {
    onset(field, v);
    onclose(true);
  }
  function outside(e) {
    if (!menu?.contains(e.target) && !subEl?.contains(e.target) && !anchor?.contains(e.target)) onclose(false);
  }
</script>

<svelte:window onpointerdown={outside} onresize={place} />

{#snippet subList(k)}
  <div
    class="sub"
    class:fly={side}
    role="menu"
    tabindex="-1"
    aria-label={k === 'r' ? t('vodfilter.rating.title') : t('vodfilter.watch.title')}
    bind:this={subEl}
    style={side ? `left:${side.left}px;top:${side.top}px;width:${side.w}px` : null}
    onkeydown={side ? key : null}
  >
    {#each k === 'r' ? RATINGS : WATCH as v (v)}
      {@const on = (k === 'r' ? r : ws) === v}
      <button role="menuitemradio" aria-checked={on} class:on disabled={!idx} onclick={() => pick(k, v)}>
        <svg class="ck" viewBox="0 0 16 16" aria-hidden="true"><path d="M3 8.5l3.2 3L13 4.5" /></svg>
        <span>{k === 'r' ? rLabel(v) : wLabel(v)}</span>
      </button>
    {/each}
  </div>
{/snippet}

{#if pos}
  <div
    class="m"
    role="menu"
    tabindex="-1"
    aria-label={t('vodfilter.menu')}
    bind:this={menu}
    onkeydown={key}
    style:left={`${pos.left}px`}
    style:top={pos.top != null ? `${pos.top}px` : null}
    style:bottom={pos.bottom != null ? `${pos.bottom}px` : null}
    style:width={`${pos.w}px`}
    style:max-height={`${pos.max}px`}
  >
    <div class="hd" role="presentation">{t('vodfilter.sortBy')}</div>
    {#each menuSorts(hasQ) as s (s)}
      <button role="menuitemradio" aria-checked={sort === s} class:on={sort === s} disabled={!idx} onclick={() => pick('sort', s)}>
        <svg class="ck" viewBox="0 0 16 16" aria-hidden="true"><path d="M3 8.5l3.2 3L13 4.5" /></svg>
        <span>{t(`vodfilter.sort.${s}`)}</span>
      </button>
    {/each}
    <hr />
    {#each [['r', 'rating'], ['ws', 'watch']] as [k, n] (k)}
      <button
        role="menuitem"
        aria-haspopup="menu"
        aria-expanded={sub === k}
        class="row"
        class:act={k === 'r' ? r : ws}
        data-sub={k}
        bind:this={rows[k]}
        onclick={() => (sub === k ? closeSub() : openSub(k))}
      >
        {#if k === 'r'}
          <svg class="ic" viewBox="0 0 16 16" aria-hidden="true"><path d="M8 1.8l1.9 3.9 4.3.6-3.1 3 .7 4.3L8 11.6l-3.8 2 .7-4.3-3.1-3 4.3-.6z" /></svg>
        {:else}
          <svg class="ic" viewBox="0 0 16 16" aria-hidden="true"><path d="M1.5 8s2.4-4.5 6.5-4.5S14.5 8 14.5 8 12.1 12.5 8 12.5 1.5 8 1.5 8z" /><circle cx="8" cy="8" r="2" /></svg>
        {/if}
        <span class="lb">{t(`vodfilter.${n}.title`)}</span>
        <small>{k === 'r' ? (r ? rLabel(r) : '') : ws ? wLabel(ws) : ''}</small>
        <svg class="ar" class:down={sub === k && !side} viewBox="0 0 16 16" aria-hidden="true"><path d="M6 3.5L11 8l-5 4.5z" /></svg>
      </button>
      {#if sub === k && !side}{@render subList(k)}{/if}
    {/each}
    {#if onsaverow && idx}
      <!-- dev111 (F3): this filter as a smart row on Home (name dialog in the grid page) -->
      <hr />
      <button role="menuitem" class="row" data-saverow onclick={() => (onclose(true), onsaverow())}>
        <svg class="ic" viewBox="0 0 16 16" aria-hidden="true"><path d="M2 3.5h12M2 8h7M2 12.5h7M12 9.5v5M9.5 12h5" /></svg>
        <span class="lb">{t('smart.save')}</span>
      </button>
    {/if}
  </div>
  {#if sub && side}{@render subList(sub)}{/if}
{/if}

<style>
  .m,
  .sub.fly {
    position: fixed;
    z-index: 70;
    overflow-y: auto;
    overscroll-behavior: contain;
    padding: 6px;
    border-radius: 14px;
    border: 1px solid var(--border);
    background: var(--panel);
    color: var(--text);
    box-shadow: 0 12px 36px rgba(0, 0, 0, 0.38);
    animation: pop 0.12s ease-out;
    transform-origin: top right;
  }
  .sub.fly {
    max-height: min(260px, calc(100vh - 16px));
  }
  .sub:not(.fly) {
    padding: 2px 0 4px 18px;
  }
  @keyframes pop {
    from {
      opacity: 0;
      transform: scale(0.97) translateY(-4px);
    }
  }
  .hd {
    padding: 8px 10px 6px;
    font-size: 0.7rem;
    font-weight: 600;
    letter-spacing: 0.08em;
    text-transform: uppercase;
    color: var(--muted);
  }
  button {
    display: flex;
    align-items: center;
    gap: 10px;
    width: 100%;
    min-height: 36px;
    padding: 7px 10px;
    border: none;
    border-radius: 9px;
    background: transparent;
    color: inherit;
    font: inherit;
    font-size: 0.86rem;
    text-align: left;
    cursor: pointer;
  }
  button:hover:not(:disabled) {
    background: var(--hover);
  }
  button:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: -2px;
  }
  button:disabled {
    opacity: 0.5;
    cursor: default;
  }
  button.on {
    background: var(--accent-soft);
    color: var(--accent);
  }
  svg {
    flex: none;
    width: 15px;
    height: 15px;
  }
  .ck path {
    fill: none;
    stroke: currentColor;
    stroke-width: 2;
    stroke-linecap: round;
    stroke-linejoin: round;
    visibility: hidden;
  }
  .on .ck path {
    visibility: visible;
  }
  .ic {
    fill: none;
    stroke: currentColor;
    stroke-width: 1.4;
    stroke-linejoin: round;
    opacity: 0.8;
  }
  .lb {
    flex: 1;
  }
  .row small {
    color: var(--muted);
    font-size: 0.75rem;
  }
  .row.act small,
  .row.act .ic {
    color: var(--accent);
    opacity: 1;
  }
  .ar {
    width: 12px;
    height: 12px;
    fill: currentColor;
    opacity: 0.6;
  }
  .ar.down {
    transform: rotate(90deg);
  }
  hr {
    border: none;
    border-top: 1px solid var(--border);
    margin: 6px 4px;
  }
  @media (prefers-reduced-motion: reduce) {
    .m,
    .sub.fly {
      animation: none;
    }
  }
</style>
