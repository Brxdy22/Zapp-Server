<script>
  // "Who's watching?" (lazy chunk). main.js mounts it instead of the app when several profiles exist and this
  // browser has not picked one; also opened over the app from the switcher (overlay). Picking stores the
  // choice and reloads. Arrow keys move between tiles (D-pad).
  import { onMount } from 'svelte';
  import { P, initial, switchTo } from './profiles.svelte.js';
  import { t } from './i18n.svelte.js';
  import { who } from './session.js';
  import { shows } from './access.js';
  import { TV } from './tv.js';

  let { overlay = false, onclose = null } = $props();
  let grid;

  onMount(() => {
    grid?.querySelector('button.tile')?.focus();
  });

  function key(e) {
    if (e.key === 'Escape' && onclose) return e.preventDefault(), onclose();
    // TV: Up/Down leave the tiles (D-pad down to Manage / Close), Left/Right walk them
    const k = (TV ? { ArrowRight: 1, ArrowLeft: -1 } : { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 })[e.key];
    if (!k) return;
    const bs = [...grid.querySelectorAll('button.tile')];
    const i = bs.indexOf(document.activeElement);
    if (i < 0) return;
    e.preventDefault();
    bs[(i + k + bs.length) % bs.length].focus();
  }
  function manage() {
    if (overlay) {
      onclose?.();
      location.hash = '#/settings';
    } else {
      // first-load picker: keep Default, open Settings (the Profiles section is there)
      location.hash = '#/settings';
      switchTo(1);
    }
  }
</script>

<div class="pp" class:overlay role="dialog" aria-modal="true" aria-labelledby="pp-h" tabindex="-1" onkeydown={key}>
  <h1 id="pp-h">{t('profiles.who')}</h1>
  <div class="grid" bind:this={grid}>
    {#each P.list as p (p.id)}
      <button class="tile" class:on={overlay && p.id === P.active} onclick={() => (overlay && p.id === P.active ? onclose?.() : switchTo(p.id))}>
        <span class="av" style:background={p.color || '#4cc3ff'}>{p.emoji || initial(p)}</span>
        <span class="nm">{p.name}</span>
      </button>
    {/each}
  </div>
  <div class="foot">
    {#if shows(who, 'profiles')}<button class="link" onclick={manage}>{t('profiles.manage')}</button>{/if}
    {#if overlay}<button class="link" onclick={() => onclose?.()}>{t('common.close')}</button>{/if}
  </div>
</div>

<style>
  .pp {
    --pbg: var(--bg, #0f1114);
    --ptext: var(--text, #e8eaed);
    --pmuted: var(--muted, #9aa0a8);
    --pacc: var(--accent, #4cc3ff);
    min-height: 100vh;
    min-height: 100dvh;
    box-sizing: border-box;
    padding: 24px 16px;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 28px;
    background: var(--pbg);
    color: var(--ptext);
    font-family: system-ui, sans-serif;
    outline: none;
  }
  /* light theme (Settings > Layout > Theme): html.light */
  :global(html.light) .pp:not(.overlay) {
    --pbg: #f4f5f7;
    --ptext: #15181c;
    --pmuted: #5c636d;
    --pacc: #0071aa;
  }

  .overlay {
    position: fixed;
    inset: 0;
    z-index: 200;
  }
  h1 {
    margin: 0;
    font-size: clamp(1.4rem, 4vw, 2.4rem);
    font-weight: 600;
    text-align: center;
  }
  .grid {
    display: flex;
    flex-wrap: wrap;
    justify-content: center;
    gap: 20px;
    max-width: 900px;
  }
  .tile {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 10px;
    padding: 6px;
    background: none;
    border: 0;
    color: var(--pmuted);
    cursor: pointer;
    font: inherit;
    border-radius: 12px;
  }
  .av {
    width: clamp(84px, 22vw, 128px);
    aspect-ratio: 1;
    border-radius: 12px;
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: clamp(2rem, 7vw, 3.4rem);
    font-weight: 700;
    color: #fff;
    text-shadow: 0 1px 3px rgba(0, 0, 0, 0.35);
    outline: 3px solid transparent;
    outline-offset: 3px;
  }
  .tile:hover,
  .tile:focus-visible {
    color: var(--ptext);
    outline: none;
  }
  .tile:hover .av,
  .tile:focus-visible .av,
  .tile.on .av {
    outline-color: var(--ptext);
  }
  .nm {
    max-width: 140px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .foot {
    display: flex;
    gap: 16px;
  }
  .link {
    background: none;
    border: 1px solid var(--pmuted);
    color: var(--pmuted);
    padding: 8px 16px;
    border-radius: 8px;
    font: inherit;
    cursor: pointer;
  }
  .link:hover,
  .link:focus-visible {
    color: var(--ptext);
    border-color: var(--ptext);
  }
</style>
