<script>
  // TV multiview (TV mode only, own lazy chunk; mounted by Player.svelte while 2+ tiles have a channel).
  // Places the tiles by count (mvnav.js: 2 side by side, 3 big + 2, 4 = 2x2, spotlight = hero) with inline
  // rects on the positional tile boxes (CSS only: no <video> moves, no reload). Full screen: the tiles box is
  // the one focus stop; arrows move a white cursor ring to the nearest tile, OK gives that tile the sound
  // (accent speaker badge), OK on the sound tile = its control bar. CH+/- zap the sound tile (Player.svelte).
  import { onDestroy } from 'svelte';
  import { P, T, MV, mvHook, setActive, retry } from './player.svelte.js';
  import { placeTiles, neighbor } from './mvnav.js';
  import { t as tt } from './i18n.svelte.js';
  import { cap, count } from './mvtv.js';

  let { host, stages, full, onbar, onfull, refocus } = $props();

  const DIRS = { ArrowLeft: 'left', ArrowRight: 'right', ArrowUp: 'up', ArrowDown: 'down' };
  const filled = $derived(T.map((t) => !!t.ch));
  const rects = $derived(placeTiles(MV.order, filled, P.spot, -1));
  const pc = (v) => `${Math.round(v * 10000) / 100}%`;
  const box = (r) => `left:${pc(r.x)};top:${pc(r.y)};width:${pc(r.w)};height:${pc(r.h)}`;

  // Inline rects on Player.svelte's tile boxes (it sets no style on them)
  $effect(() => {
    rects.forEach((r, i) => {
      const el = stages[i];
      if (el) el.style.cssText = r ? box(r) + (r.off ? ';visibility:hidden' : '') : '';
    });
  });

  // Cursor: a tile with a channel, the sound tile when the grid opens
  $effect(() => {
    if (full) MV.cur = P.active;
  });
  $effect(() => {
    if (!rects[MV.cur]) MV.cur = P.active;
  });

  // Chrome (names, count chip): shows on open and on every key, hides after 4 s
  let chrome = $state(true);
  let chromeT = 0;
  function wake() {
    chrome = true;
    clearTimeout(chromeT);
    chromeT = setTimeout(() => (chrome = false), 4000);
  }
  $effect(() => {
    full;
    P.ch; // a zap: show the names again
    wake();
  });

  mvHook.key = (e, t, onBar) => {
    if (!full || onBar || t !== host) return undefined;
    const d = DIRS[e.key];
    if (!d) return undefined;
    wake();
    const j = neighbor(rects, MV.cur, d);
    if (j >= 0) MV.cur = j;
    return true;
  };

  function ok() {
    wake();
    const i = MV.cur;
    if (!T[i]?.ch) return;
    if (T[i].error) return retry(i);
    if (i === P.active) onbar();
    else setActive(i);
  }
  $effect(() => {
    const h = host;
    if (!h) return;
    h.addEventListener('tvok', ok);
    return () => h.removeEventListener('tvok', ok);
  });

  onDestroy(() => {
    clearTimeout(chromeT);
    if (mvHook.key) mvHook.key = null;
    stages.forEach((el) => el && (el.style.cssText = ''));
    queueMicrotask(refocus); // back to one tile in full screen: its stage takes the focus
  });
</script>

<div class="mvo" class:full aria-hidden="true">
  {#each rects as r, i (i)}
    {#if r && !r.off}
      <div class="cell" style={box(r)}>
        {#if i === P.active}
          <span class="aud"><svg viewBox="0 0 24 24"><path d="M4 9h4l5-4v14l-5-4H4zM17 8a5 5 0 0 1 0 8" /></svg></span>
        {/if}
        {#if full && chrome}
          <span class="name">{#if T[i].ch?.number != null}<b>{T[i].ch.number}</b>{/if}{T[i].ch?.name ?? ''}</span>
        {/if}
        {#if full && i === MV.cur && T[i].error}
          <span class="hint">{tt('mv.okRetry')}</span>
        {/if}
      </div>
    {/if}
  {/each}
  {#if full && rects[MV.cur]}
    <div class="ring" style={box(rects[MV.cur])}></div>
  {/if}
  {#if full && chrome}
    <div class="chip">{tt('mv.count', { n: count(), max: cap() })} · {tt('mv.backExit')}</div>
  {/if}
</div>

<style>
  /* Over the tiles, same box (the player has no header on TV). No transitions: cheap paint, hole punch safe. */
  .mvo {
    position: absolute;
    inset: 0;
    z-index: 4;
    pointer-events: none;
    color: #fff;
  }
  .cell,
  .ring {
    position: absolute;
    box-sizing: border-box;
  }
  .ring {
    border: 4px solid #fff;
    box-shadow: inset 0 0 0 2px rgb(0 0 0 / 0.6);
  }
  .aud {
    position: absolute;
    top: 6px;
    right: 6px;
    display: grid;
    place-items: center;
    width: 22px;
    height: 22px;
    border-radius: 50%;
    background: var(--accent);
    color: var(--on-accent);
  }
  .full .aud {
    top: 14px;
    right: 14px;
    width: 40px;
    height: 40px;
  }
  .aud svg {
    width: 60%;
    height: 60%;
    fill: none;
    stroke: currentColor;
    stroke-width: 2;
    stroke-linecap: round;
    stroke-linejoin: round;
  }
  .name {
    position: absolute;
    left: 12px;
    bottom: 10px;
    max-width: calc(100% - 24px);
    padding: 4px 10px;
    border-radius: 6px;
    background: rgb(0 0 0 / 0.7);
    font-size: 1rem;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .name b {
    margin-right: 8px;
    opacity: 0.8;
  }
  .hint {
    position: absolute;
    left: 50%;
    bottom: 22%;
    transform: translateX(-50%);
    padding: 4px 12px;
    border-radius: 999px;
    background: var(--accent);
    color: var(--on-accent);
    font-weight: 600;
    white-space: nowrap;
  }
  .chip {
    position: absolute;
    top: 14px;
    left: 50%;
    transform: translateX(-50%);
    padding: 6px 16px;
    border-radius: 999px;
    background: rgb(0 0 0 / 0.75);
    font-size: 0.95rem;
    white-space: nowrap;
  }
</style>
