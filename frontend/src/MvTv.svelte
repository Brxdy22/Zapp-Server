<script>
  // TV multiview (TV mode only, own lazy chunk; mounted by Player.svelte while 2+ tiles have a channel).
  // Places the tiles by count (mvnav.js: 2 side by side, 3 big + 2, 4 = 2x2, spotlight = hero) with inline
  // rects on the positional tile boxes (CSS only: no <video> moves, no reload). Full screen: the tiles box is
  // the one focus stop; arrows move a white cursor ring to the nearest tile, OK gives that tile the sound
  // (accent speaker badge), OK on the sound tile = its control bar. CH+/- zap the sound tile (Player.svelte).
  // Hold OK = tile menu (full screen this tile, spotlight, move, remove). One tile full screen: the others
  // pause (kept mounted, no reload on return). Back: move mode, one tile, then "Leave multiview?".
  import { onDestroy, onMount, tick } from 'svelte';
  import { P, T, MV, mvHook, setActive, retry, closeTile, toggleSpotlight, holdTile, saveTiles } from './player.svelte.js';
  import { placeTiles, neighbor, swapTiles, backStep } from './mvnav.js';
  import { t as tt } from './i18n.svelte.js';
  import { openActs } from './watch.svelte.js';
  import { cap, count, startPick } from './mvtv.js';

  let { host, stages, full, onbar, onfull, refocus } = $props();

  const DIRS = { ArrowLeft: 'left', ArrowRight: 'right', ArrowUp: 'up', ArrowDown: 'down' };
  let solo = $state(-1); // tile shown full screen, -1 = the grid
  let move = $state(false); // move mode: arrows swap the cursor tile
  let dlg = $state(false); // "Leave multiview?"
  let dlgEl = $state();
  let anc = $state(); // menu anchor (cursor tile)
  const filled = $derived(T.map((t) => !!t.ch));
  const rects = $derived(placeTiles(MV.order, filled, P.spot, solo));
  const pc = (v) => `${Math.round(v * 10000) / 100}%`;
  const box = (r) => `left:${pc(r.x)};top:${pc(r.y)};width:${pc(r.w)};height:${pc(r.h)}`;

  // Inline rects on Player.svelte's tile boxes (it sets no style on them). Only a changed rect is written: a
  // zap or a sound change touches no tile box (no style recalc / relayout of the videos).
  const put = [];
  $effect(() => {
    rects.forEach((r, i) => {
      const el = stages[i];
      const css = r ? box(r) + (r.off ? ';visibility:hidden' : '') : '';
      if (el && put[i] !== css) el.style.cssText = put[i] = css;
    });
  });

  // Cursor: a tile with a channel, the sound tile when the grid opens
  $effect(() => {
    if (!full) return;
    MV.cur = mvHook.cur ?? P.active; // back from a change-channel pick: that tile
    mvHook.cur = null;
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

  // One tile full screen: it gets the sound, the others pause; back to the grid = they play on
  function toSolo(i) {
    if (!T[i]?.ch) return;
    solo = i;
    move = false;
    setActive(i);
    T.forEach((t, j) => j !== i && t.ch && holdTile(j, true));
  }
  function endSolo() {
    if (solo < 0) return;
    MV.cur = solo;
    solo = -1;
    T.forEach((t, j) => t.ch && holdTile(j, false));
  }
  $effect(() => {
    if (solo >= 0 && (!T[solo].ch || !full)) endSolo(); // removed, or full screen left by the bar
  });
  $effect(() => {
    if (!full) (move = false), (dlg = false);
  });

  function swap(j) {
    const r = swapTiles(MV.order, P.spot, MV.cur, j);
    MV.order = r.order;
    if (r.spot !== P.spot) toggleSpotlight(r.spot);
    saveTiles();
  }

  // Leave dialog
  let dlgAt = 0;
  function openDlg() {
    dlg = true;
    dlgAt = Date.now();
    tick().then(() => dlgEl?.querySelector('button')?.focus({ preventScroll: true }));
  }
  function closeDlg() {
    dlg = false;
    host?.focus({ preventScroll: true });
  }
  function toGuide() {
    dlg = false;
    onfull(false); // tiles keep playing in the dock
  }
  function exitMv() {
    dlg = false;
    T.forEach((t, j) => j !== P.active && t.ch && closeTile(j)); // the sound tile stays, full screen
  }

  // Back: one step per press; a held Back (fast repeats) takes one step only
  let lastEsc = 0;
  function back() {
    const now = Date.now();
    const held = now - lastEsc < 250;
    lastEsc = now;
    if (held) return true;
    wake();
    const st = backStep({ dlg, move, solo: solo >= 0 });
    if (st === 'dlg') {
      if (now - dlgAt > 400) closeDlg();
    } else if (st === 'move') move = false;
    else if (st === 'solo') endSolo();
    else openDlg();
    return true;
  }

  mvHook.key = (e, t, onBar) => {
    if (!full || onBar) return undefined;
    if (dlg) return e.key === 'Escape' ? back() : !dlgEl?.contains(t); // in the dialog: tvnav moves, OK presses
    if (t !== host) return undefined;
    if (e.key === 'Escape') return back();
    if (solo >= 0) return undefined; // Up/Down zap, Left/Right control bar (Player.svelte)
    const d = DIRS[e.key];
    if (!d) return undefined;
    wake();
    const j = neighbor(rects, MV.cur, d);
    if (j >= 0) move ? swap(j) : (MV.cur = j);
    return true;
  };

  function ok() {
    wake();
    if (move) return (move = false);
    if (solo >= 0) return onbar();
    const i = MV.cur;
    if (!T[i]?.ch) return;
    if (T[i].error) return retry(i);
    if (i === P.active) onbar();
    else setActive(i);
  }
  // Hold OK: menu of the cursor tile (ActMenu, focus back on the grid)
  function hold() {
    wake();
    const i = solo >= 0 ? solo : MV.cur;
    if (!T[i]?.ch || move) return;
    const items =
      solo >= 0
        ? [{ label: tt('mv.grid'), run: endSolo }]
        : [
            { label: tt('mv.solo'), run: () => toSolo(i) },
            { label: tt('mv.chg'), run: () => startPick(i) },
            { label: tt(P.spot === i ? 'mv.spotOff' : 'mv.spotOn'), run: () => toggleSpotlight(i) },
            { label: tt('mv.move'), run: () => ((MV.cur = i), (move = true)) },
          ];
    if (solo < 0 && count() < cap()) items.push({ label: tt('mv.addCh'), run: () => startPick() });
    items.push({ label: tt('mv.remove'), run: () => closeTile(i) });
    openActs(anc || host, items, host);
  }
  $effect(() => {
    const h = host;
    if (!h) return;
    h.addEventListener('tvok', ok);
    h.addEventListener('tvhold', hold);
    return () => {
      h.removeEventListener('tvok', ok);
      h.removeEventListener('tvhold', hold);
    };
  });

  // Busy provider (502 busy): a short card, OK on it retries once (no auto-retry, it only fights for the slot)
  const busy = (i) => T[i].error === tt('player.err.busy');

  // Probe (localStorage zapp.mvprobe = 1): every 5 s per tile, decoded / dropped frames, size, buffer ahead.
  // For tuning only (which TV keeps up with how many tiles); hls.js errors are logged by the player already.
  onMount(() => {
    let on = false;
    try {
      on = localStorage.getItem('zapp.mvprobe') === '1';
    } catch {}
    if (!on) return;
    const id = setInterval(() => {
      const out = stages.map((el, i) => {
        const v = el?.querySelector('video');
        if (!v || !T[i].ch) return null;
        const q = v.getVideoPlaybackQuality?.();
        const b = v.buffered.length ? v.buffered.end(v.buffered.length - 1) - v.currentTime : 0;
        return `${i + 1}${i === P.active ? '*' : ''} ${v.videoWidth}x${v.videoHeight} rs${v.readyState} ${q ? `${q.droppedVideoFrames}/${q.totalVideoFrames}` : '-'} buf${b.toFixed(1)}${v.paused ? ' paused' : ''}`;
      });
      console.info('[mvprobe]', out.filter(Boolean).join(' | '));
    }, 5000);
    return () => clearInterval(id);
  });

  onDestroy(() => {
    clearTimeout(chromeT);
    if (solo >= 0) T.forEach((t, j) => t.ch && holdTile(j, false));
    if (mvHook.key) mvHook.key = null;
    stages.forEach((el) => el && (el.style.cssText = ''));
    queueMicrotask(refocus); // back to one tile in full screen: its stage takes the focus
  });
</script>

<div class="mvo" class:full aria-hidden="true">
  {#each rects as r, i (i)}
    {#if r && !r.off}
      <div class="cell" style={box(r)}>
        {#if i === P.active && solo < 0}
          <span class="aud"><svg viewBox="0 0 24 24"><path d="M4 9h4l5-4v14l-5-4H4zM17 8a5 5 0 0 1 0 8" /></svg></span>
        {/if}
        {#if full && chrome}
          <span class="name">{#if T[i].ch?.number != null}<b>{T[i].ch.number}</b>{/if}{T[i].ch?.name ?? ''}</span>
        {/if}
        {#if T[i].error && (busy(i) || !full)}
          <span class="busy">{busy(i) ? tt(full ? 'mv.busy' : 'mv.busyShort') : tt('player.failed')}</span>
        {/if}
        {#if full && i === MV.cur && T[i].error && solo < 0}
          <span class="hint">{tt('mv.okRetry')}</span>
        {/if}
      </div>
    {/if}
  {/each}
  {#if full && rects[MV.cur]}
    <div class="anc" class:ring={solo < 0} class:move style={box(solo >= 0 ? rects[solo] : rects[MV.cur])} bind:this={anc}></div>
  {/if}
  {#if full && (chrome || move)}
    <div class="chip">
      {#if move}{tt('mv.moving')}{:else if solo >= 0}{tt('mv.backGrid')}{:else}{tt('mv.count', { n: count(), max: cap() })} · {tt('mv.backExit')}{/if}
    </div>
  {/if}
</div>
{#if dlg}
  <div class="dlg" role="dialog" aria-modal="true" aria-label={tt('mv.leaveQ')} bind:this={dlgEl}>
    <p>{tt('mv.leaveQ')}</p>
    <div class="btns">
      <button onclick={toGuide}>{tt('mv.toGuide')}</button>
      <button onclick={exitMv}>{tt('mv.exit')}</button>
    </div>
    <small>{tt('mv.exitHint')}</small>
  </div>
{/if}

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
  .anc {
    position: absolute;
    box-sizing: border-box;
  }
  .ring {
    border: 4px solid #fff;
    box-shadow: inset 0 0 0 2px rgb(0 0 0 / 0.6);
  }
  .ring.move {
    border-color: var(--accent);
    border-style: dashed;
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
  .busy {
    position: absolute;
    left: 50%;
    top: 50%;
    transform: translate(-50%, -50%);
    max-width: 90%;
    padding: 3px 10px;
    border-radius: 6px;
    background: #000;
    font-size: 0.65rem;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .full .busy {
    font-size: 1rem;
    white-space: normal;
    text-align: center;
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
  .dlg {
    position: absolute;
    left: 50%;
    top: 50%;
    z-index: 8;
    transform: translate(-50%, -50%);
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 14px;
    min-width: 360px;
    padding: 24px 32px;
    border-radius: 14px;
    background: var(--panel);
    color: var(--text);
    border: 1px solid var(--border);
  }
  .dlg p {
    margin: 0;
    font-size: 1.3rem;
    font-weight: 600;
  }
  .dlg small {
    color: var(--muted);
  }
  .btns {
    display: flex;
    gap: 12px;
  }
  .btns button {
    padding: 10px 22px;
    font: inherit;
    border: 0;
    border-radius: 999px;
    background: var(--hover);
    color: var(--text);
  }
  .btns button:focus-visible {
    background: var(--accent);
    color: var(--on-accent);
  }
</style>
