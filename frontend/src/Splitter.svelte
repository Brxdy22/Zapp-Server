<script>
  import { P, setDockH, dockLimits } from './player.svelte.js';
  // def: default height in px for this page (used when nothing is saved)
  let { def } = $props();
  const h = $derived(P.dockH ?? def());

  function down(e) {
    if (e.button !== 0) return;
    e.preventDefault();
    const y0 = e.clientY;
    const h0 = h;
    const move = (m) => setDockH(h0 + m.clientY - y0, false);
    const up = () => {
      removeEventListener('pointermove', move);
      removeEventListener('pointerup', up);
      setDockH(P.dockH);
    };
    addEventListener('pointermove', move);
    addEventListener('pointerup', up);
  }

  function key(e) {
    const step = e.shiftKey ? 64 : 16;
    if (e.key === 'ArrowUp') setDockH(h - step);
    else if (e.key === 'ArrowDown') setDockH(h + step);
    else if (e.key === 'Home') setDockH(dockLimits().min);
    else if (e.key === 'End') setDockH(dockLimits().max);
    else if (e.key === 'Enter') setDockH(null);
    else return;
    e.preventDefault();
  }
</script>

<!-- Focusable separator is valid ARIA (window splitter pattern) -->
<!-- svelte-ignore a11y_no_noninteractive_tabindex, a11y_no_noninteractive_element_interactions -->
<div
  class="split"
  role="separator"
  aria-orientation="horizontal"
  aria-label="Resize player (double-click or Enter to reset)"
  aria-valuenow={Math.round(h)}
  aria-valuemin={dockLimits().min}
  aria-valuemax={dockLimits().max}
  tabindex="0"
  onpointerdown={down}
  ondblclick={() => setDockH(null)}
  onkeydown={key}
>
  <span></span>
</div>

<style>
  .split {
    flex: none;
    height: 12px;
    margin: -6px 0;
    display: grid;
    place-items: center;
    cursor: row-resize;
    touch-action: none;
    border-radius: 6px;
  }
  .split span {
    width: 48px;
    height: 4px;
    border-radius: 2px;
    background: var(--border);
  }
  .split:hover span,
  .split:focus-visible span {
    background: var(--accent);
  }
</style>
