<script>
  import { untrack } from 'svelte';
  import {
    P, T, host, attach, save, tryPlay, togglePlay, retry, setMuted, setVolume, close,
    setActive, closeTile, suspendOthers, resumeOthers,
  } from './player.svelte.js';

  let box; // moved between Live dock and floating layer; never remounted
  let layer;
  let videos = [];

  const docked = $derived(!!P.dockEl && !P.floating);
  const show = $derived(docked || !!P.ch);

  // Floating geometry (x, y, w); height follows 16:9 + header
  const HEAD = 36;
  const MIN_W = 240;
  let geo = $state(loadGeo());

  function loadGeo() {
    try {
      const g = JSON.parse(localStorage.getItem('zapp.float'));
      if (g && typeof g.x === 'number') return g;
    } catch {}
    return null;
  }
  function clamp(g) {
    const vw = innerWidth;
    const vh = innerHeight;
    const w = Math.min(Math.max(MIN_W, g.w), vw - 16);
    const h = (w * 9) / 16 + HEAD;
    return {
      w,
      x: Math.min(Math.max(8, g.x), vw - w - 8),
      y: Math.min(Math.max(8, g.y), vh - h - 8),
    };
  }
  const pos = $derived.by(() => {
    if (geo) return clamp(geo);
    const w = 360;
    return clamp({ w, x: innerWidth - w - 16, y: innerHeight - (w * 9) / 16 - HEAD - 16 });
  });

  $effect(() => {
    host.box = box;
    host.layer = layer;
    videos.forEach((v, i) => attach(i, v));
  });

  // Other tiles run only while docked on the Live page
  $effect(() => {
    const d = docked;
    untrack(() => (d ? resumeOthers() : suspendOthers()));
  });

  // Keys 1-4 select a tile (not while typing)
  $effect(() => {
    const on = (e) => {
      const t = e.target;
      if (!docked || e.ctrlKey || e.metaKey || e.altKey || !/^[1-4]$/.test(e.key)) return;
      if (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName)) return;
      setActive(+e.key - 1);
    };
    addEventListener('keydown', on);
    return () => removeEventListener('keydown', on);
  });

  const multi = $derived(docked && P.layout > 1);

  $effect(() => {
    const target = docked ? P.dockEl : layer;
    if (target && box.parentNode !== target) target.appendChild(box);
  });

  function drag(e, mode) {
    if (e.button !== 0) return;
    e.preventDefault();
    const start = { ...pos, px: e.clientX, py: e.clientY };
    const move = (m) => {
      const dx = m.clientX - start.px;
      const dy = m.clientY - start.py;
      geo = clamp(mode === 'move' ? { ...start, x: start.x + dx, y: start.y + dy } : { ...start, w: start.w + dx });
    };
    const up = () => {
      removeEventListener('pointermove', move);
      removeEventListener('pointerup', up);
      save('zapp.float', geo);
    };
    addEventListener('pointermove', move);
    addEventListener('pointerup', up);
  }

  // Return: dock on the current page if it has a dock, else go to Live
  function dock() {
    P.floating = false;
    if (!P.dockEl && P.ch) location.hash = `#/live/${P.ch.id}`;
  }

  // Drag the docked player out: becomes the floating player under the pointer
  function popDrag(e) {
    if (e.button !== 0) return;
    const w = clamp({ x: 0, y: 0, w: geo?.w ?? 360 }).w;
    geo = clamp({ w, x: e.clientX - w / 2, y: e.clientY - HEAD / 2 });
    P.floating = true;
    drag(e, 'move');
  }

  $effect(() => {
    const on = () => geo && (geo = clamp(geo));
    addEventListener('resize', on);
    return () => removeEventListener('resize', on);
  });
</script>

<div class="layer" bind:this={layer}></div>

<div
  bind:this={box}
  class="player"
  class:docked
  class:floating={!docked}
  hidden={!show}
  style={docked ? '' : `left:${pos.x}px;top:${pos.y}px;width:${pos.w}px`}
>
  {#if !docked}
    <div class="head" onpointerdown={(e) => drag(e, 'move')} role="toolbar" tabindex="-1" aria-label="Mini player">
      <span class="title">{P.ch?.name ?? ''}</span>
      <button onpointerdown={(e) => e.stopPropagation()} onclick={togglePlay} aria-label={P.paused ? 'Play' : 'Pause'}>
        <svg viewBox="0 0 24 24"><path d={P.paused ? 'M7 5l12 7-12 7z' : 'M7 5h4v14H7zM13 5h4v14h-4z'} /></svg>
      </button>
      <button onpointerdown={(e) => e.stopPropagation()} onclick={() => setMuted(!P.muted)} aria-label={P.muted ? 'Unmute' : 'Mute'}>
        <svg viewBox="0 0 24 24"><path d={P.muted ? 'M4 9h4l5-4v14l-5-4H4zM17 9l5 6M22 9l-5 6' : 'M4 9h4l5-4v14l-5-4H4zM17 8a5 5 0 0 1 0 8'} /></svg>
      </button>
      <input
        class="vol"
        type="range"
        min="0"
        max="1"
        step="0.05"
        value={P.muted ? 0 : P.volume}
        oninput={(e) => setVolume(+e.currentTarget.value)}
        onpointerdown={(e) => e.stopPropagation()}
        aria-label="Volume"
      />
      <button onpointerdown={(e) => e.stopPropagation()} onclick={dock} aria-label="Dock player">
        <svg viewBox="0 0 24 24"><path d="M4 5h16v14H4zM4 10h16" /></svg>
      </button>
      <button onpointerdown={(e) => e.stopPropagation()} onclick={close} aria-label="Close">
        <svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18" /></svg>
      </button>
    </div>
  {/if}
  <div class="tiles" class:multi class:four={multi && P.layout === 4}>
    {#each [0, 1, 2, 3] as i (i)}
      {@const t = T[i]}
      {@const act = i === P.active}
      <!-- svelte-ignore a11y_no_static_element_interactions -->
      <div
        class="screen"
        class:active={multi && act}
        hidden={!(docked ? i < P.layout : act)}
        onpointerdown={() => setActive(i)}
        role="group"
        aria-label={`Tile ${i + 1}${act ? ', active' : ''}: ${t.ch?.name ?? 'empty'}`}
      >
        <!-- svelte-ignore a11y_media_has_caption -->
        <video bind:this={videos[i]} controls={docked && act && !!t.ch} autoplay playsinline></video>
        {#if docked && !t.ch}
          <div class="empty">Pick a channel</div>
        {/if}
        {#if multi && t.ch}
          <div class="thead" onpointerdown={(e) => act && popDrag(e)}>
            <span class="title">{i + 1}. {t.ch.name}</span>
            <button
              onpointerdown={(e) => e.stopPropagation()}
              onclick={() => (act ? setMuted(!P.muted) : setActive(i))}
              aria-label={act && !P.muted ? 'Mute' : 'Unmute'}
            >
              <svg viewBox="0 0 24 24"
                ><path d={act && !P.muted ? 'M4 9h4l5-4v14l-5-4H4zM17 8a5 5 0 0 1 0 8' : 'M4 9h4l5-4v14l-5-4H4zM17 9l5 6M22 9l-5 6'} /></svg
              >
            </button>
            <button onpointerdown={(e) => e.stopPropagation()} onclick={() => closeTile(i)} aria-label="Close tile">
              <svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18" /></svg>
            </button>
          </div>
        {:else if docked && act && t.ch}
          <div class="grab" onpointerdown={popDrag} title="Drag to pop out"><span></span></div>
        {/if}
        {#if t.error}
          <div class="err" role="alert">
            <p>Playback failed</p>
            <small>{t.error}</small>
            <button class="retry" onclick={() => retry(i)}>Retry</button>
          </div>
        {:else if t.blocked}
          <button class="overlay" onclick={() => tryPlay(i)} aria-label="Play">
            <svg viewBox="0 0 24 24"><path d="M7 5l12 7-12 7z" /></svg>
          </button>
        {/if}
      </div>
    {/each}
  </div>
  {#if !docked}
    <!-- svelte-ignore a11y_no_static_element_interactions -->
    <div class="grip" onpointerdown={(e) => drag(e, 'size')}></div>
  {/if}
</div>

<style>
  .player {
    background: #000;
    border-radius: var(--radius);
    overflow: hidden;
  }
  .player.floating {
    position: fixed;
    z-index: 50;
    background: var(--surface);
    border: 1px solid var(--border);
    box-shadow: 0 10px 30px rgba(0, 0, 0, 0.45);
  }
  .tiles {
    display: grid;
    gap: 3px;
    background: #000;
  }
  .tiles.multi {
    grid-template-columns: 1fr 1fr;
  }
  .multi video {
    max-height: var(--dock-h, 55vh);
  }
  .four video {
    max-height: calc(var(--dock-h, 55vh) / 2 - 2px);
  }
  .screen[hidden] {
    display: none;
  }
  .screen.active::after {
    content: '';
    position: absolute;
    inset: 0;
    border: 2px solid var(--accent);
    pointer-events: none;
    z-index: 2;
  }
  .empty {
    position: absolute;
    inset: 0;
    display: grid;
    place-items: center;
    color: #aaa;
    font-size: 0.9rem;
  }
  .thead {
    position: absolute;
    top: 0;
    left: 0;
    right: 0;
    z-index: 3;
    display: flex;
    align-items: center;
    gap: 2px;
    padding: 2px 4px 2px 10px;
    color: #fff;
    background: linear-gradient(rgba(0, 0, 0, 0.7), transparent);
    opacity: 0;
    transition: opacity 0.15s;
    touch-action: none;
  }
  .screen.active .thead {
    cursor: grab;
  }
  .screen:hover .thead,
  .screen:focus-within .thead {
    opacity: 1;
  }
  .thead button {
    color: #fff;
  }
  .screen {
    position: relative;
    display: flex;
    justify-content: center;
    background: #000;
  }
  video {
    display: block;
    width: 100%;
    aspect-ratio: 16 / 9;
    background: #000;
  }
  .docked video {
    max-height: var(--dock-h, 55vh);
  }
  .head {
    display: flex;
    align-items: center;
    gap: 2px;
    height: 36px;
    padding: 0 4px 0 10px;
    cursor: move;
    touch-action: none;
    user-select: none;
  }
  .title {
    flex: 1;
    min-width: 0;
    font-size: 0.85rem;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  button {
    flex: none;
    display: grid;
    place-items: center;
    width: 30px;
    height: 30px;
    padding: 0;
    color: var(--text);
    background: none;
    border: 0;
    border-radius: 8px;
    cursor: pointer;
  }
  button:hover {
    background: var(--hover);
  }
  .vol {
    width: 64px;
    accent-color: var(--accent);
  }
  svg {
    width: 18px;
    height: 18px;
    fill: none;
    stroke: currentColor;
    stroke-width: 1.8;
    stroke-linecap: round;
    stroke-linejoin: round;
  }
  .grab {
    position: absolute;
    top: 0;
    left: 0;
    right: 0;
    height: 28px;
    display: grid;
    place-items: center;
    cursor: grab;
    touch-action: none;
    opacity: 0;
    background: linear-gradient(rgba(0, 0, 0, 0.55), transparent);
    transition: opacity 0.15s;
  }
  .screen:hover .grab {
    opacity: 1;
  }
  .grab span {
    width: 40px;
    height: 4px;
    border-radius: 2px;
    background: rgba(255, 255, 255, 0.8);
  }
  .err {
    position: absolute;
    inset: 0;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 6px;
    padding: 12px;
    text-align: center;
    color: #eee;
    background: rgba(0, 0, 0, 0.75);
  }
  .err p {
    margin: 0;
    font-weight: 600;
  }
  .err small {
    color: #bbb;
    word-break: break-word;
  }
  .retry {
    width: auto;
    padding: 6px 16px;
    font: inherit;
    color: var(--on-accent);
    background: var(--accent);
    border-radius: 999px;
  }
  .retry:hover {
    background: var(--accent);
  }
  .overlay {
    position: absolute;
    inset: 0;
    margin: auto;
    width: 64px;
    height: 64px;
    border-radius: 50%;
    background: var(--accent);
    color: var(--on-accent);
  }
  .overlay:hover {
    background: var(--accent);
  }
  .overlay svg {
    width: 28px;
    height: 28px;
    fill: currentColor;
  }
  .grip {
    position: absolute;
    right: 0;
    bottom: 0;
    width: 16px;
    height: 16px;
    cursor: nwse-resize;
    touch-action: none;
    background: linear-gradient(135deg, transparent 50%, var(--accent) 50%);
    opacity: 0.7;
  }
  @media (max-width: 700px) {
    .player.floating {
      left: auto !important;
      top: auto !important;
      right: 8px;
      bottom: calc(64px + env(safe-area-inset-bottom, 0px));
      width: 220px !important;
    }
    .head {
      cursor: default;
    }
    .vol,
    .grip {
      display: none;
    }
  }
</style>
