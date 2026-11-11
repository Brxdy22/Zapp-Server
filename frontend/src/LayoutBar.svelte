<script>
  // Header buttons for a Layout (boxes.svelte.js): hint, lock, Add box, Reset layout, Save layout.
  let { L } = $props();
</script>

<span class="hint">{L.locked ? 'Layout locked' : 'Drag a box title to reorder, its corner to resize'}</span>
<button
  class="reset lock"
  class:on={L.locked}
  type="button"
  aria-pressed={L.locked}
  aria-label="Lock layout"
  title={L.locked ? 'Layout locked · click to unlock and edit' : 'Lock layout (no drag, resize, add or remove)'}
  onclick={() => L.setLocked(!L.locked)}
>
  <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true">
    <rect x="3" y="7" width="10" height="7" rx="1.5" fill="currentColor" />
    <path
      d={L.locked ? 'M5.5 7V5a2.5 2.5 0 0 1 5 0v2' : 'M5.5 7V5a2.5 2.5 0 0 1 5 0'}
      fill="none"
      stroke="currentColor"
      stroke-width="1.6"
      stroke-linecap="round"
    />
  </svg>
</button>
{#if !L.locked}
  <button class="reset" type="button" aria-expanded={L.picker} onclick={() => (L.picker = !L.picker)}>
    {L.picker ? 'Done' : 'Add box'}
  </button>
  <button class="reset" type="button" disabled={L.isDefault} onclick={() => L.resetLayout()}>Reset layout</button>
{/if}
<button
  class="reset save"
  type="button"
  disabled={!L.dirty || L.saving}
  title={L.dirty ? 'Save this layout for every browser' : 'Layout matches the saved one'}
  onclick={() => L.saveLayout()}
>
  {#if L.dirty && !L.saving}<i class="dot" aria-hidden="true"></i>{/if}{L.saving ? 'Saving…' : L.dirty ? 'Save layout' : 'Saved'}
</button>
{#if L.saveErr}<span class="err">Save failed: {L.saveErr}</span>{/if}

<style>
  .hint {
    margin-left: auto;
    font-size: 12px;
    color: var(--muted);
  }
  .reset {
    font: inherit;
    font-size: 12px;
    padding: 3px 10px;
    border-radius: 6px;
    border: 1px solid var(--border);
    background: var(--hover);
    color: var(--text);
    cursor: pointer;
  }
  .reset:disabled {
    opacity: 0.5;
    cursor: default;
  }
  .reset.lock {
    display: inline-flex;
    align-items: center;
    padding: 3px 7px;
    color: var(--muted);
  }
  .lock.on {
    color: var(--accent);
    border-color: var(--accent);
  }
  .save {
    display: inline-flex;
    align-items: center;
    gap: 6px;
  }
  .dot {
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: var(--accent);
  }
  .err {
    color: #ff7a7a;
    font-size: 13px;
  }
  @media (max-width: 500px) {
    .hint {
      display: none;
    }
    .lock {
      margin-left: auto;
    }
  }
</style>
