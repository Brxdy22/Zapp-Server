<script>
  // Dashboard activity filter (shown with 2+ profiles): this profile (default), all, or one other profile.
  // Changing it re-runs the page's poll at once (it reads P.scope); nothing else.
  import { P } from './profiles.svelte.js';
  // i18n chunk only when the filter shows (the Dashboard chunk does not carry the catalogue otherwise)
  let t = $state(() => '');
  $effect(() => {
    if (P.list.length > 1) import('./i18n.svelte.js').then((m) => (t = m.t));
  });
</script>

{#if P.list.length > 1}
  <label class="pf">
    <span>{t('profiles.usage')}</span>
    <select bind:value={P.scope} aria-label={t('profiles.usage')}>
      <option value="">{t('profiles.thisProfile')}</option>
      <option value="all">{t('profiles.usageAll')}</option>
      {#each P.list.filter((p) => p.id !== P.active) as p (p.id)}<option value={String(p.id)}>{p.name}</option>{/each}
    </select>
  </label>
{/if}

<style>
  .pf {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    font-size: 0.8rem;
    color: var(--muted);
    margin: 0 0 8px;
    max-width: 100%;
  }
  select {
    font: inherit;
    padding: 3px 8px;
    border-radius: 7px;
    border: 1px solid var(--border);
    background: var(--block);
    color: var(--text);
    max-width: 60vw;
  }
</style>
