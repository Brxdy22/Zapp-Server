<script>
  // TV control bar of the live player (TV mode only, own lazy chunk; Player.svelte owns keys and timing).
  // OK on the playing tile (docked, side spot or full screen) brings it up. Rows: channel info (full screen),
  // live rewind (jump back / forward by the skip step, LIVE; SeekBar.svelte), then play/pause, channel
  // down/up (Live page), mute, audio/subtitles, full screen on/off. data-nav-trap while up: the D-pad stays in.
  import { P, T, togglePlay, setMuted, exit, activeVideo, activeHls } from './player.svelte.js';
  import { t as tt } from './i18n.svelte.js';
  import SeekBar from './SeekBar.svelte';
  import { startPick } from './mvtv.js';
  import { RC } from './recent.svelte.js';

  let { on, muted, full, onzap, onfull, onrecent, el = $bindable() } = $props();
  const err = $derived(!!T[P.active].error);
  // full screen: the Live recents (RecentRow.svelte, last 8 other channels) under the buttons; a chip zaps the
  // same tile (no extra stream, nothing preloaded)
  const akey = () => `ch:${T[P.active].ch?.id}`;
  const recents = $derived(full && RC.list.some((c) => c.id !== P.ch?.id));
</script>

<div class="tvbar" class:on class:full bind:this={el} data-nav-trap={on ? '' : undefined}>
  {#if full}
    <div class="tvinfo">
      {#if P.ch?.number != null}<span class="tvnum">{P.ch.number}</span>{/if}
      <b>{P.ch?.name ?? ''}</b>
      {#if err}<small>{tt('player.failed')}</small>{/if}
    </div>
  {/if}
  {#if !err}<SeekBar tv {on} />{/if}
  <div class="tvbtns">
    <button onclick={togglePlay} aria-label={P.paused ? tt('player.play') : tt('player.pause')}>
      <svg viewBox="0 0 24 24"><path d={P.paused ? 'M7 5l12 7-12 7z' : 'M7 5h4v14H7zM13 5h4v14h-4z'} /></svg>
    </button>
    {#if P.dockEl}
      <button onclick={() => onzap(-1)} aria-label={tt('player.chDown')}>
        <svg viewBox="0 0 24 24"><path d="M6 9l6 6 6-6" /></svg>
      </button>
      <button onclick={() => onzap(1)} aria-label={tt('player.chUp')}>
        <svg viewBox="0 0 24 24"><path d="M6 15l6-6 6 6" /></svg>
      </button>
    {/if}
    <button onclick={() => setMuted(!P.muted)} aria-label={muted ? tt('player.unmute') : tt('player.mute')}>
      <svg viewBox="0 0 24 24"><path d={muted ? 'M4 9h4l5-4v14l-5-4H4zM17 9l5 6M22 9l-5 6' : 'M4 9h4l5-4v14l-5-4H4zM17 8a5 5 0 0 1 0 8'} /></svg>
    </button>
    {#if !err}
      <span class="tvtrk">{#await import('./LiveTracks.svelte') then M}<M.default look="bar" />{/await}</span>
      <!-- player toolbox: stream info, picture, sleep, Go live (lazy) -->
      <span class="tvtrk">{#await import('./Toolbox.svelte') then M}<M.default live look="bar" video={activeVideo} hls={activeHls} akey={akey} />{/await}</span>
    {/if}
    <!-- multiview: the guide picks channels (mvtv.js) -->
    <button onclick={() => startPick()} aria-label={tt('mv.addBtn')}>
      <svg viewBox="0 0 24 24"><path d="M3 5h8v6H3zM13 5h8v6h-8zM3 13h8v6H3zM17 13v6M14 16h6" /></svg>
    </button>
    <button onclick={exit} aria-label={tt('player.exitAria')}>
      <svg viewBox="0 0 24 24"><path d="M12 3v8M7.5 6.2a7 7 0 1 0 9 0" /></svg>
    </button>
    <button onclick={onfull} aria-label={tt(full ? 'player.fullExit' : 'player.fullEnter')}>
      <svg viewBox="0 0 24 24"><path d={full ? 'M9 4v5H4M15 4v5h5M9 20v-5H4M15 20v-5h5' : 'M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5'} /></svg>
    </button>
  </div>
  {#if recents && on}
    <!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
    <div class="tvrecent" onclick={() => onrecent?.()}>{#await import('./RecentRow.svelte') then M}<M.default />{/await}</div>
  {/if}
</div>

<style>
  .tvrecent {
    padding: 6px 0 0;
  }
  .tvbar {
    position: absolute;
    left: 0;
    right: 0;
    bottom: 0;
    z-index: 6;
    display: flex;
    flex-direction: column;
    gap: 14px;
    padding: 56px 40px 28px;
    color: #fff;
    background: linear-gradient(transparent, rgb(0 0 0 / 0.85));
    visibility: hidden; /* hidden = not focusable (tvnav.js skips it) */
    pointer-events: none;
  }
  .tvbar.on {
    visibility: visible;
    pointer-events: auto;
  }
  .tvinfo {
    min-width: 0;
    display: flex;
    align-items: baseline;
    gap: 12px;
    font-size: 1.4rem;
  }
  .tvinfo b {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .tvinfo small {
    color: #f88;
    font-size: 0.9rem;
  }
  .tvnum {
    color: var(--accent);
    font-weight: 700;
  }
  .tvbtns {
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 12px;
  }
  /* docked / side spot: small tile, compact bar */
  .tvbar:not(.full) {
    gap: 6px;
    padding: 24px 8px 8px;
  }
  .tvbar:not(.full) .tvbtns {
    gap: 6px;
  }
  .tvbar:not(.full) button {
    width: 34px;
    height: 34px;
  }
  .tvbar:not(.full) svg {
    width: 20px;
    height: 20px;
  }
  .tvbar:not(.full) :global(.seek.tv) {
    gap: 4px;
  }
  .tvbar:not(.full) :global(.seek.tv button) {
    height: 30px;
    min-width: 30px;
    padding: 0 6px;
    font-size: 0.75rem;
  }
  button {
    display: grid;
    place-items: center;
    width: 48px;
    height: 48px;
    padding: 0;
    color: #fff;
    background: rgb(255 255 255 / 0.14);
    border: 0;
    border-radius: 50%;
    cursor: pointer;
  }
  svg {
    width: 26px;
    height: 26px;
    fill: none;
    stroke: currentColor;
    stroke-width: 1.8;
    stroke-linecap: round;
    stroke-linejoin: round;
  }
</style>
