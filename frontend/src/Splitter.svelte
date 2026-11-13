<script>
  import { P, setDockH, dockLimits } from './player.svelte.js';
  import { t } from './i18n.svelte.js';
  // def: default height in px for this page (used when nothing is saved)
  // onchange(h): called after user resizes (h = null on reset)
  let { def, onchange = () => {} } = $props();
  function set(v, persist = true) {
    setDockH(v, persist);
    onchange(P.dockH);
  }
  const h = $derived(P.dockH ?? def());

  function down(e) {
    if (e.button !== 0) return;
    e.preventDefault();
    const y0 = e.clientY;
    const h0 = h;
    // At most one resize per frame (each one re-lays out the page)
    let want = null;
    let raf = 0;
    const flush = () => {
      raf = 0;
      if (want != null) set(want, false);
      want = null;
    };
    const move = (m) => {
      want = h0 + m.clientY - y0;
      if (!raf) raf = requestAnimationFrame(flush);
    };
    const up = () => {
      removeEventListener('pointermove', move);
      removeEventListener('pointerup', up);
      cancelAnimationFrame(raf);
      flush();
      set(P.dockH);
    };
    addEventListener('pointermove', move);
    addEventListener('pointerup', up);
  }

  function key(e) {
    const step = e.shiftKey ? 64 : 16;
    if (e.key === 'ArrowUp') set(h - step);
    else if (e.key === 'ArrowDown') set(h + step);
    else if (e.key === 'Home') set(dockLimits().min);
    else if (e.key === 'End') set(dockLimits().max);
    else if (e.key === 'Enter') set(null);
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
  aria-label={t('layout.resizePlayer')}
  aria-valuenow={Math.round(h)}
  aria-valuemin={dockLimits().min}
  aria-valuemax={dockLimits().max}
  tabindex="0"
  onpointerdown={down}
  ondblclick={() => set(null)}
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
