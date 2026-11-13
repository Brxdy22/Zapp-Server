<script>
  // Vertical drag handle for a column width (window splitter pattern).
  // onchange(v, done): v = new width (null = reset), done = persist now
  import { t } from './i18n.svelte.js';
  let { value, min, max, label = null, onchange } = $props();
  let el;

  function down(e) {
    if (e.button !== 0) return;
    e.preventDefault();
    el.setPointerCapture(e.pointerId);
    const x0 = e.clientX;
    const w0 = value;
    // At most one resize per frame (high-rate mice fire pointermove >60/s)
    let want = null;
    let raf = 0;
    const flush = () => {
      raf = 0;
      if (want != null) onchange(want, false);
      want = null;
    };
    const move = (m) => {
      want = w0 + m.clientX - x0;
      if (!raf) raf = requestAnimationFrame(flush);
    };
    const end = () => {
      el.removeEventListener('pointermove', move);
      el.removeEventListener('lostpointercapture', end);
      cancelAnimationFrame(raf);
      flush();
      onchange(value, true);
    };
    el.addEventListener('pointermove', move);
    el.addEventListener('lostpointercapture', end);
  }

  function key(e) {
    const step = e.shiftKey ? 64 : 16;
    if (e.key === 'ArrowLeft') onchange(value - step, true);
    else if (e.key === 'ArrowRight') onchange(value + step, true);
    else if (e.key === 'Home') onchange(min, true);
    else if (e.key === 'End') onchange(max, true);
    else if (e.key === 'Enter') onchange(null, true);
    else return;
    e.preventDefault();
  }
</script>

<!-- Focusable separator is valid ARIA (window splitter pattern) -->
<!-- svelte-ignore a11y_no_noninteractive_tabindex, a11y_no_noninteractive_element_interactions -->
<div
  class="colsplit"
  bind:this={el}
  role="separator"
  aria-orientation="vertical"
  aria-label={t('layout.resizeHint', { label: label ?? t('layout.resizeCol') })}
  aria-valuenow={Math.round(value)}
  aria-valuemin={min}
  aria-valuemax={Math.round(max)}
  tabindex="0"
  style="left:{value - 4}px"
  onpointerdown={down}
  ondblclick={() => onchange(null, true)}
  onkeydown={key}
></div>

<style>
  .colsplit {
    position: absolute;
    top: 0;
    bottom: 0;
    width: 8px;
    z-index: 4;
    cursor: col-resize;
    touch-action: none;
  }
  .colsplit::after {
    content: '';
    position: absolute;
    top: 0;
    bottom: 0;
    left: 3px;
    width: 2px;
    background: transparent;
    transition: background 0.12s;
  }
  .colsplit:hover::after,
  .colsplit:focus-visible::after {
    background: var(--accent);
  }
  .colsplit:focus-visible {
    outline: none;
  }
</style>
