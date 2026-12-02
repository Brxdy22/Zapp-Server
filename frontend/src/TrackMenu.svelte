<script>
  // Audio + subtitle picker (live and VOD players). Lazy chunk: the players load it with {#await import}.
  // ctl: { live, load() -> {audio, audioCur, subs, subCur, cc}, pickAudio(id, track), pickSub(id|-1|'cc', track) }
  // Keyboard: Enter/Space/ArrowDown on the button opens it on the checked item; Up/Down/Home/End move;
  // Esc closes back to the button; Tab closes. Fixed position (never clipped by the player box).
  import { tick } from 'svelte';
  import { t, locale } from './i18n.svelte.js';
  import { label } from './tracks.js';
  import { zoom, unzoom } from './tv.js';

  // look: 'bar' (VOD control bar), 'head' (mini player header), 'overlay' (on the live video)
  let { ctl, look = 'bar' } = $props();

  let open = $state(false);
  let data = $state(null);
  let btn;
  let menu = $state();
  let pos = $state('');

  const name = (tr, n) => label(tr, locale()) || t('tracks.track', { n: n + 1 });

  async function show() {
    open = true;
    place();
    data = await ctl.load();
    if (!open) return;
    if (!data) return hide();
    await tick();
    place();
    (menu?.querySelector('[aria-checked="true"]') || menu?.querySelector('[role^="menuitem"]'))?.focus();
  }
  function hide(focus = true) {
    open = false;
    if (focus) btn?.focus();
  }
  function place() {
    if (!btn) return;
    const z = zoom(); // TV scale: style px = screen px / zoom
    const r = unzoom(btn.getBoundingClientRect(), z);
    const vw = innerWidth / z;
    const vh = innerHeight / z;
    const w = Math.min(280, vw - 16);
    const left = Math.max(8, Math.min(r.right - w, vw - w - 8));
    const up = r.top > vh - r.bottom; // more room above: open upwards
    const max = Math.max(120, (up ? r.top : vh - r.bottom) - 16);
    pos = `left:${left}px;width:${w}px;max-height:${max}px;` + (up ? `bottom:${vh - r.top + 6}px` : `top:${r.bottom + 6}px`);
  }

  function key(e) {
    const items = [...menu.querySelectorAll('[role^="menuitem"]')];
    const k = items.indexOf(document.activeElement);
    let n = -1;
    if (e.key === 'ArrowDown') n = (k + 1) % items.length;
    else if (e.key === 'ArrowUp') n = (k - 1 + items.length) % items.length;
    else if (e.key === 'Home') n = 0;
    else if (e.key === 'End') n = items.length - 1;
    else if (e.key === ' ' || e.key === 'Enter') {
      // handled here: the players' own Space (play/pause) must not see it
      e.preventDefault();
      return items[k]?.click();
    } else if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      return hide();
    } else if (e.key === 'Tab') return hide(false);
    else return;
    e.preventDefault();
    items[n]?.focus();
  }
  function btnKey(e) {
    if ((e.key === 'ArrowDown' && !open) || e.key === ' ' || e.key === 'Enter') {
      e.preventDefault(); // not the players' Space / Enter
      open ? hide() : show();
    }
  }
  const pickA = (a) => (ctl.pickAudio(a.id, a), hide());
  const pickS = (id, s) => (ctl.pickSub(id, s), hide());

  // outside click / resize / page scroll closes
  $effect(() => {
    if (!open) return;
    const down = (e) => !menu?.contains(e.target) && !btn?.contains(e.target) && hide(false);
    const away = (e) => !(e.target instanceof Node && menu?.contains(e.target)) && hide(false);
    // only a scroll that moves the button (page, its scroller), not eg the guide grid following the clock
    const moved = (e) => (e.target === document || (e.target instanceof Node && e.target.contains(btn))) && away(e);
    addEventListener('pointerdown', down, true);
    addEventListener('resize', away);
    addEventListener('scroll', moved, { capture: true, passive: true });
    return () => {
      removeEventListener('pointerdown', down, true);
      removeEventListener('resize', away);
      removeEventListener('scroll', moved, { capture: true });
    };
  });
</script>

<button
  bind:this={btn}
  class="tbtn {look}"
  aria-haspopup="menu"
  aria-expanded={open}
  aria-label={t('tracks.button')}
  title={t('tracks.button')}
  onpointerdown={(e) => e.stopPropagation()}
  onclick={() => (open ? hide() : show())}
  onkeydown={btnKey}
>
  <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 5h18v14H3zM6 11h4M12 11h6M6 15h7M15 15h3" /></svg>
</button>

{#if open}
  <!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
  <div
    bind:this={menu}
    class="tmenu"
    role="menu"
    tabindex="-1"
    aria-label={t('tracks.button')}
    style={pos}
    onkeydown={key}
    onpointerdown={(e) => e.stopPropagation()}
  >
    {#if !data}
      <p class="hint">{t('tracks.loading')}</p>
    {:else}
      <div class="grp" role="group" aria-label={t('tracks.audio')}>
        <b>{t('tracks.audio')}</b>
        {#each data.audio as a (a.id)}
          <button role="menuitemradio" aria-checked={a.id === data.audioCur} onclick={() => pickA(a)}>
            <span class="dot" aria-hidden="true"></span><span class="nm">{name(a, a.id)}</span>
            {#if a.extra}<small>{a.extra}</small>{/if}
          </button>
        {/each}
        {#if data.audio.length < 2}<p class="hint">{t('tracks.noAudio')}</p>{/if}
        {#if ctl.live && data.audio.length > 1}<p class="hint">{t('tracks.liveNote')}</p>{/if}
      </div>
      <div class="grp" role="group" aria-label={t('tracks.subs')}>
        <b>{t('tracks.subs')}</b>
        <button role="menuitemradio" aria-checked={data.subCur < 0} onclick={() => pickS(-1, null)}>
          <span class="dot" aria-hidden="true"></span><span class="nm">{t('tracks.off')}</span>
        </button>
        {#each data.subs as s (s.id)}
          <button role="menuitemradio" aria-checked={s.id === data.subCur} onclick={() => pickS(s.id, s)}>
            <span class="dot" aria-hidden="true"></span><span class="nm">{name(s, s.id)}</span>
            {#if s.forced}<small>{t('tracks.forced')}</small>{/if}
            {#if s.online}<small>{t('osubs.online')}</small>{/if}
          </button>
        {/each}
        {#if data.search && ctl.openSearch}
          <!-- dev114 (F6): online search (lazy dialog, VodPlayer); the 'osubs' strings came with this chunk's open -->
          <button role="menuitem" onclick={() => (hide(), ctl.openSearch())}>
            <span class="dot srch" aria-hidden="true"></span><span class="nm">{t('osubs.search')}</span>
          </button>
        {/if}
        {#if data.cc === 'offer'}
          <button role="menuitemradio" aria-checked="false" onclick={() => pickS('cc', null)}>
            <span class="dot" aria-hidden="true"></span><span class="nm">{t('tracks.cc')}</span>
          </button>
          <p class="hint">{t('tracks.ccHint')}</p>
        {:else if data.cc === 'none'}
          <p class="hint">{t('tracks.noCc')}</p>
        {:else if !ctl.live && !data.subs.length && !data.search}
          <p class="hint">{t('tracks.noSubs')}</p>
        {/if}
      </div>
    {/if}
  </div>
{/if}

<style>
  .tbtn {
    display: inline-grid;
    place-items: center;
    padding: 0;
    border: 0;
    border-radius: 8px;
    font: inherit;
    cursor: pointer;
    color: #fff;
  }
  .bar {
    padding: 5px 10px;
    background: rgba(255, 255, 255, 0.12);
  }
  .bar:hover,
  .bar[aria-expanded='true'] {
    background: rgba(255, 255, 255, 0.24);
  }
  .head,
  .overlay {
    width: 30px;
    height: 30px;
    background: none;
  }
  .head {
    color: var(--text, #fff);
  }
  .head:hover {
    background: var(--hover, rgba(255, 255, 255, 0.1));
  }
  .overlay:hover,
  .overlay[aria-expanded='true'] {
    background: rgba(255, 255, 255, 0.15);
  }
  .tbtn:focus-visible {
    outline: 2px solid var(--accent, #4c8dff);
    outline-offset: 1px;
  }
  .tbtn svg {
    width: 18px;
    height: 18px;
    fill: none;
    stroke: currentColor;
    stroke-width: 2;
    stroke-linecap: round;
    stroke-linejoin: round;
  }
  .tmenu {
    position: fixed;
    z-index: 200;
    overflow-y: auto;
    padding: 6px;
    border-radius: 10px;
    border: 1px solid var(--border, #333);
    background: var(--surface, #161616);
    color: var(--text, #fff);
    box-shadow: 0 10px 30px rgba(0, 0, 0, 0.5);
    font-size: 0.85rem;
    animation: tin 0.12s ease-out;
  }
  @keyframes tin {
    from {
      opacity: 0;
      transform: translateY(4px);
    }
  }
  @media (prefers-reduced-motion: reduce) {
    .tmenu {
      animation: none;
    }
  }
  .grp + .grp {
    margin-top: 6px;
    padding-top: 6px;
    border-top: 1px solid var(--divider, #2a2a2a);
  }
  b {
    display: block;
    padding: 4px 8px;
    font-size: 0.75rem;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: var(--muted, #aaa);
  }
  .grp button {
    display: flex;
    align-items: center;
    gap: 8px;
    width: 100%;
    padding: 7px 8px;
    border: 0;
    border-radius: 6px;
    background: none;
    color: inherit;
    font: inherit;
    text-align: left;
    cursor: pointer;
  }
  .grp button:hover,
  .grp button:focus-visible {
    background: rgba(255, 255, 255, 0.1);
    outline: none;
  }
  .grp button:focus-visible {
    box-shadow: inset 0 0 0 2px var(--accent, #4c8dff);
  }
  .dot {
    flex: none;
    width: 8px;
    height: 8px;
    border-radius: 50%;
    border: 1.5px solid currentColor;
    opacity: 0.5;
  }
  .srch {
    border-style: dashed;
  }
  [aria-checked='true'] .dot {
    background: var(--accent, #4c8dff);
    border-color: var(--accent, #4c8dff);
    opacity: 1;
  }
  .nm {
    flex: 1;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  small,
  .hint {
    color: var(--muted, #aaa);
    font-size: 0.75rem;
  }
  .hint {
    margin: 2px 8px 4px;
  }
</style>
