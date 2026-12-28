<script>
  // Title page: one button for the title Play starts. Own lazy chunk; nothing when the server's cache is off.
  import { DL, watchDl, dlPress, dlLabel } from './dl.svelte.js';
  import { find } from './dl.js';

  let { kind, id } = $props();
  $effect(() => watchDl());
  const item = $derived(find(DL.items, kind, id));
</script>

{#if DL.enabled}
  <button class="play ghost dl" onclick={(e) => dlPress(e.currentTarget, kind, id)}>
    <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 4v11m0 0l-4.5-4.5M12 15l4.5-4.5M5 20h14" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round" /></svg>
    {dlLabel(item)}
  </button>
  {#if DL.msg}<span class="muted" role="status">{DL.msg}</span>{/if}
{/if}
