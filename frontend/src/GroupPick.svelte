<script>
  // TV mode channel group picker on the Live page (replaces the chip row; own lazy chunk, loaded only in TV).
  // Entries with coll: true are channel collections (chancoll.js): a small list mark before the name.
  // OK opens; Up/Down (PageUp/PageDown, Home/End) move; OK picks; Back (Escape) closes. Focus stays inside
  // while open (data-nav-trap), returns to the button on close.
  import { tick } from 'svelte';

  let { items, value, label, onpick } = $props();
  let open = $state(false);
  let btn = $state();
  let list = $state();
  const cur = $derived(items.find((g) => g.id === value) ?? items[items.length - 1]);

  function to(el) {
    if (!el) return;
    el.focus({ preventScroll: true });
    el.scrollIntoView({ block: 'nearest', behavior: 'instant' });
  }
  async function show() {
    open = true;
    await tick();
    to(list?.querySelector('[aria-selected="true"]') || list?.querySelector('[role="option"]'));
  }
  function hide(focus = true) {
    open = false;
    if (focus) btn?.focus({ preventScroll: true });
  }
  function pickAt(k) {
    if (items[k]) onpick(items[k].id);
    hide();
  }
  function key(e) {
    const opts = list.querySelectorAll('[role="option"]');
    const n = opts.length;
    const k = [...opts].indexOf(document.activeElement);
    const step = { ArrowDown: 1, ArrowUp: -1, PageDown: 8, PageUp: -8 }[e.key];
    if (step) to(opts[Math.max(0, Math.min(n - 1, k + step))]);
    else if (e.key === 'Home') to(opts[0]);
    else if (e.key === 'End') to(opts[n - 1]);
    else if (e.key === 'Enter' || e.key === ' ') pickAt(k);
    else if (e.key === 'Escape') hide();
    else if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight' && e.key !== 'Tab') return; // sideways: stay put
    e.preventDefault();
  }
  // Focus left the list some other way (mouse, watchdog): close without stealing focus back
  const out = (e) => e.relatedTarget && !list?.contains(e.relatedTarget) && hide(false);
</script>

<div class="gp">
  <button
    bind:this={btn}
    class="pick"
    aria-haspopup="listbox"
    aria-expanded={open}
    aria-label={`${label}: ${cur?.name ?? ''}`}
    onclick={() => (open ? hide() : show())}
    ><span>{cur?.name ?? ''}</span><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 9l6 6 6-6" /></svg></button
  >
  {#if open}
    <!-- svelte-ignore a11y_click_events_have_key_events -->
    <div class="list" role="listbox" aria-label={label} tabindex="-1" data-nav-trap bind:this={list} onkeydown={key} onfocusout={out}>
      {#each items as g, k (g.id ?? '')}
        <div class="opt" role="option" tabindex="-1" aria-selected={g.id === value} onclick={() => pickAt(k)}
          >{#if g.coll}<svg class="cm" viewBox="0 0 24 24" aria-hidden="true"><path d="M5 6h14M5 12h14M5 18h9" /></svg>{/if}{g.name}</div
        >
      {/each}
    </div>
  {/if}
</div>

<style>
  .gp {
    position: relative;
    flex: 1;
    min-width: 0;
  }
  .pick {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    max-width: 100%;
    padding: 5px 10px 5px 14px;
    font: inherit;
    font-size: 0.85rem;
    color: var(--on-accent);
    background: var(--accent);
    border: 0;
    border-radius: 999px;
  }
  .pick span {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  svg {
    flex: none;
    width: 18px;
    height: 18px;
    fill: none;
    stroke: currentColor;
    stroke-width: 2.2;
  }
  .list {
    position: absolute;
    z-index: 40;
    top: calc(100% + 6px);
    left: 0;
    min-width: 240px;
    max-width: min(420px, 90vw);
    max-height: 360px;
    overflow-y: auto;
    padding: 6px;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 10px;
    box-shadow: 0 8px 24px rgb(0 0 0 / 0.35);
  }
  .opt {
    padding: 8px 12px;
    border-radius: 6px;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    cursor: pointer;
  }
  .cm {
    width: 15px;
    height: 15px;
    margin-right: 6px;
    vertical-align: -2px;
    stroke-width: 2.4;
    stroke-linecap: round;
  }
  .opt[aria-selected='true'] {
    color: var(--accent);
    font-weight: 600;
  }
  .opt:focus-visible,
  .opt:focus {
    outline: none;
    background: var(--accent);
    color: var(--on-accent);
  }
</style>
