<script>
  // TV full screen bar of the live player (TV mode only, own lazy chunk; Player.svelte owns keys and timing):
  // channel info + play/pause, channel down/up, mute, audio/subtitles, leave full screen.
  import { P, T, togglePlay, setMuted } from './player.svelte.js';
  import { t as tt } from './i18n.svelte.js';

  let { on, muted, onzap, onexit, el = $bindable() } = $props();
</script>

<div class="tvbar" class:on bind:this={el}>
  <div class="tvinfo">
    {#if P.ch?.number != null}<span class="tvnum">{P.ch.number}</span>{/if}
    <b>{P.ch?.name ?? ''}</b>
    {#if T[P.active].error}<small>{tt('player.failed')}</small>{/if}
  </div>
  <div class="tvbtns">
    <button onclick={togglePlay} aria-label={P.paused ? tt('player.play') : tt('player.pause')}>
      <svg viewBox="0 0 24 24"><path d={P.paused ? 'M7 5l12 7-12 7z' : 'M7 5h4v14H7zM13 5h4v14h-4z'} /></svg>
    </button>
    <button onclick={() => onzap(-1)} aria-label={tt('player.chDown')}>
      <svg viewBox="0 0 24 24"><path d="M6 9l6 6 6-6" /></svg>
    </button>
    <button onclick={() => onzap(1)} aria-label={tt('player.chUp')}>
      <svg viewBox="0 0 24 24"><path d="M6 15l6-6 6 6" /></svg>
    </button>
    <button onclick={() => setMuted(!P.muted)} aria-label={muted ? tt('player.unmute') : tt('player.mute')}>
      <svg viewBox="0 0 24 24"><path d={muted ? 'M4 9h4l5-4v14l-5-4H4zM17 9l5 6M22 9l-5 6' : 'M4 9h4l5-4v14l-5-4H4zM17 8a5 5 0 0 1 0 8'} /></svg>
    </button>
    {#if !T[P.active].error}
      <span class="tvtrk">{#await import('./LiveTracks.svelte') then M}<M.default look="bar" />{/await}</span>
    {/if}
    <button onclick={onexit} aria-label={tt('player.fullExit')}>
      <svg viewBox="0 0 24 24"><path d="M9 4v5H4M15 4v5h5M9 20v-5H4M15 20v-5h5" /></svg>
    </button>
  </div>
</div>

<style>
  .tvbar {
    position: absolute;
    left: 0;
    right: 0;
    bottom: 0;
    z-index: 6;
    display: flex;
    align-items: center;
    gap: 24px;
    padding: 56px 40px 28px;
    color: #fff;
    background: linear-gradient(transparent, rgb(0 0 0 / 0.85));
    opacity: 0;
    pointer-events: none;
    transition: opacity 0.15s;
  }
  .tvbar.on {
    opacity: 1;
    pointer-events: auto;
  }
  .tvinfo {
    flex: 1;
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
    flex: none;
    display: flex;
    align-items: center;
    gap: 12px;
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
