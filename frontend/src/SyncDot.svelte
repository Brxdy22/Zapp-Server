<script>
  // Small Dispatcharr favourites sync status at the foot of the nav.
  import { S, startSync } from './data.svelte.js';
  import { t } from './i18n.svelte.js';
  import { onMount } from 'svelte';
  onMount(startSync);

  const LABEL = {
    idle: 'sync.idle',
    syncing: 'sync.syncing',
    ok: 'sync.ok',
    error: 'sync.error',
    skipped: 'sync.skipped',
    readonly: 'sync.readonly',
    off: 'sync.off',
  };
  const kind = $derived(
    S.state === 'error' ? 'bad' : S.state === 'skipped' || S.state === 'readonly' ? 'warn'
      : S.pending || S.state === 'syncing' ? 'busy' : S.state === 'ok' ? 'good' : 'idle',
  );
  const title = $derived(
    t(S.pending && S.state === 'ok' ? 'sync.waiting' : LABEL[S.state] || 'sync.label') +
      (S.error ? ` (${S.error})` : '') +
      (S.lastOk ? t('sync.last', { time: new Date(S.lastOk * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) }) : ''),
  );
</script>

{#if S.state !== 'off'}
  <div class="sync {kind}" {title} role="status" aria-label={title}>
    <span class="dot"></span><span class="txt">{t('sync.short')}</span>
  </div>
{/if}

<style>
  .sync {
    margin-top: auto;
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 6px;
    padding: 6px 4px;
    font-size: 0.7rem;
    color: var(--muted);
    cursor: default;
  }
  .dot {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: var(--muted);
    opacity: 0.6;
  }
  .good .dot {
    background: #3fb950;
    opacity: 1;
  }
  .busy .dot {
    background: var(--accent);
    opacity: 1;
    animation: pulse 1.2s ease-in-out infinite;
  }
  .warn .dot {
    background: #d29922;
    opacity: 1;
  }
  .bad .dot {
    background: #f85149;
    opacity: 1;
  }
  @keyframes pulse {
    50% {
      opacity: 0.3;
    }
  }
  @media (prefers-reduced-motion: reduce) {
    .busy .dot {
      animation: none;
    }
  }
  @media (max-width: 700px) {
    .sync {
      display: none;
    }
  }
</style>
