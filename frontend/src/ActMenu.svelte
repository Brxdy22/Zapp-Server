<script>
  // Small action menu under (or above) a "more" button (own lazy chunk, mounted by App while AM is set):
  // Continue watching / watched actions. Fixed coords from the anchor, so no row or scroll box clips it.
  // Up/Down/Home/End move, Enter / OK picks, Esc / Back / Left closes and gives focus back to the anchor.
  // Its keys stop here (the page, rows and the TV D-pad nav never see them).
  import { onMount, tick } from 'svelte';
  import { menuMove, placeBox } from './vodfilter.js';
  import { zoom, unzoom } from './tv.js';
  import { AM, closeActs } from './watch.svelte.js';

  let menu = $state();
  let pos = $state(null);
  const anchor = AM.anchor;
  const back = AM.back || anchor;
  const W = 260;

  function place() {
    if (!anchor?.isConnected) return close(false);
    const z = zoom(); // TV scale: style px = screen px / zoom
    const r = unzoom(anchor.getBoundingClientRect(), z);
    const vw = innerWidth / z; // opens toward the middle of the screen
    const vh = innerHeight / z,
      h = 16 + 40 * AM.items.length;
    const p = placeBox(r, W, h, vw, vh, r.left + r.width / 2 < vw / 2 ? 'start' : 'end');
    // never past the screen edge (a long menu, an anchor low on the screen)
    if (p.top != null && p.top + h > vh - 8) p.top = Math.max(8, vh - 8 - h);
    if (p.bottom != null && vh - p.bottom - h < 8) p.bottom = Math.max(8, vh - 8 - h);
    pos = p;
  }
  function close(refocus = true) {
    closeActs();
    if (refocus && back?.isConnected) back.focus({ preventScroll: true });
  }
  onMount(() => {
    place();
    tick().then(() => menu?.querySelector('button')?.focus({ preventScroll: true }));
    const onScroll = (e) => !menu?.contains(e.target) && close(false); // fixed box would drift from its button
    addEventListener('scroll', onScroll, true);
    return () => removeEventListener('scroll', onScroll, true);
  });

  function key(e) {
    e.stopPropagation();
    if (e.key === 'Escape' || e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
      e.preventDefault();
      return close();
    }
    if (e.key === 'Tab') return close(false);
    // a held Enter (key repeat) that opened the menu must not pick its first item too (TV: tvnav.js okKeys)
    if (e.key === 'Enter' && e.repeat) return e.preventDefault();
    const els = [...menu.querySelectorAll('button')];
    const j = menuMove(e.key, els.indexOf(document.activeElement), els.length);
    if (j < 0) return;
    e.preventDefault();
    els[j].focus();
  }
  function run(it) {
    close();
    it.run();
  }
  function outside(e) {
    if (!menu?.contains(e.target) && !anchor?.contains(e.target)) close(false);
  }
</script>

<svelte:window onpointerdown={outside} onresize={place} />

{#if pos}
  <div
    class="am"
    role="menu"
    tabindex="-1"
    bind:this={menu}
    onkeydown={key}
    style:left={`${pos.left}px`}
    style:top={pos.top != null ? `${pos.top}px` : null}
    style:bottom={pos.bottom != null ? `${pos.bottom}px` : null}
    style:width={`${pos.w}px`}
  >
    {#each AM.items as it (it.label)}
      <button role="menuitem" onclick={() => run(it)}>{it.label}</button>
    {/each}
  </div>
{/if}

<style>
  .am {
    box-sizing: border-box;
    position: fixed;
    z-index: 70;
    display: flex;
    flex-direction: column;
    gap: 2px;
    padding: 6px;
    border-radius: 14px;
    border: 1px solid var(--border);
    background: var(--panel);
    color: var(--text);
    box-shadow: 0 12px 36px rgba(0, 0, 0, 0.38);
    max-height: calc(100vh - 16px); /* a long list (channel collections): scrolls, focus keeps the item in view */
    overflow-y: auto;
  }
  button {
    flex: none;
    display: block;
    width: 100%;
    min-height: 36px;
    padding: 7px 12px;
    border: none;
    border-radius: 9px;
    background: transparent;
    color: inherit;
    font: inherit;
    font-size: 0.86rem;
    text-align: left;
    cursor: pointer;
  }
  button:hover {
    background: var(--hover);
  }
  button:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: -2px;
  }
</style>
