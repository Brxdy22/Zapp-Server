<script>
  // Dispatcharr sync status at the foot of the nav: favourites sync (App Data) + the server's change watch
  // (dwatch.py: channels, EPG, App Data). Shows when Zapp last matched Dispatcharr ("Synced" + time); a click
  // looks again at once. The label clock ticks every 30 s, only while the tab is visible.
  import { S, startSync, syncClick } from './data.svelte.js';
  import { t } from './i18n.svelte.js';
  import { TV } from './tv.js';
  import { onMount } from 'svelte';
  import { syncAgo } from './syncago.js';

  let now = $state(Date.now());
  onMount(() => {
    startSync();
    const tick = setInterval(() => document.visibilityState === 'visible' && (now = Date.now()), 30e3);
    const vis = () => document.visibilityState === 'visible' && (now = Date.now());
    document.addEventListener('visibilitychange', vis);
    return () => (clearInterval(tick), document.removeEventListener('visibilitychange', vis));
  });

  const LABEL = {
    idle: 'sync.idle',
    syncing: 'sync.syncing',
    ok: 'sync.ok',
    error: 'sync.error',
    skipped: 'sync.skipped',
    readonly: 'sync.readonly',
    off: 'sync.off',
  };
  const dwBad = $derived(S.dw.state === 'error');
  const kind = $derived(
    S.state === 'error' || dwBad ? 'bad' : S.state === 'skipped' || S.state === 'readonly' ? 'warn'
      : S.busy || S.pending || S.state === 'syncing' ? 'busy' : S.state === 'ok' || S.dw.state === 'ok' ? 'good' : 'idle',
  );
  // last time Zapp matched Dispatcharr: the change watch's last good check, else the favourites sync
  const last = $derived(Math.max(S.dw.ok || 0, S.state === 'ok' ? S.lastOk || 0 : 0));
  const hm = (s) => new Date(s * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  const when = $derived(last ? syncAgo(last * 1000, now, hm) : null);
  const line = $derived(when ? (when.n != null ? t(when.key, { n: when.n }) : when.key === 'at' ? hm(last) : t(when.key)) : '');
  const title = $derived(
    [
      t(S.pending && S.state === 'ok' ? 'sync.waiting' : LABEL[S.state] || 'sync.label') + (S.error ? ` (${S.error})` : ''),
      S.dw.mode === 'off' ? t('sync.watchOff') : dwBad ? t('sync.watchErr', { error: S.dw.error }) : t(`sync.every_${S.dw.mode}`),
      last ? t('sync.lastOk', { time: hm(last) }) : '',
      S.dw.changed ? t('sync.lastChange', { time: hm(S.dw.changed) }) : '',
      t(kind === 'bad' ? 'sync.clickErr' : 'sync.clickNow'),
    ].filter(Boolean).join('. '),
  );
  // Sync error: a click opens a small panel with the reason (TV / touch cannot hover the title) and Retry
  const reason = $derived([S.state === 'error' ? S.error : '', dwBad ? S.dw.error : ''].filter(Boolean).join(' · '));
  let open = $state(false);
  $effect(() => {
    if (kind !== 'bad') open = false;
  });
  function click() {
    if (kind === 'bad') open = !open;
    else syncClick();
  }
  const retry = () => (syncClick(), (open = false));
</script>

{#if S.state !== 'off' || S.dw.mode !== 'off'}
  <button type="button" class="sync {kind}" {title} aria-label={title} aria-expanded={kind === 'bad' ? open : undefined}
    tabindex={TV && kind !== 'bad' ? -1 : undefined} onclick={click}>
    <span class="top"><span class="dot"></span><span class="txt">{kind === 'bad' ? t('sync.short_err') : t('sync.short')}</span></span>
    {#if line}<span class="ago">{line}</span>{/if}
  </button>
  {#if open}
    <div class="why" role="alert">
      <b>{t('sync.error')}</b>
      <p>{reason || t('sync.noReason')}</p>
      {#if last}<p class="ago">{t('sync.lastOk', { time: hm(last) })}</p>{/if}
      <div class="acts">
        <button type="button" onclick={retry}>{t('sync.retry')}</button>
        <button type="button" onclick={() => (open = false)}>{t('common.close')}</button>
      </div>
    </div>
  {/if}
{/if}

<style>
  .sync {
    margin-top: auto;
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 1px;
    padding: 5px 2px;
    border: 0;
    border-radius: 8px;
    background: transparent;
    font: inherit;
    font-size: 0.7rem;
    line-height: 1.2;
    color: var(--muted);
    cursor: pointer;
  }
  .sync:hover {
    background: var(--hover);
  }
  .bad {
    font-size: 0.75rem;
  }
  .bad .txt {
    text-decoration: underline dotted;
  }
  .why {
    position: fixed;
    left: 96px;
    bottom: 12px;
    z-index: 70; /* over the players (50-60) */
    width: 280px;
    max-width: calc(100vw - 112px);
    box-sizing: border-box;
    padding: 12px 14px;
    border-radius: var(--radius);
    border: 1px solid var(--border);
    background: var(--surface);
    color: var(--text);
    font-size: 0.85rem;
    box-shadow: 0 6px 20px rgba(0, 0, 0, 0.4);
  }
  .why p {
    margin: 6px 0 0;
    overflow-wrap: anywhere;
    color: var(--muted);
  }
  .acts {
    display: flex;
    gap: 8px;
    margin-top: 10px;
  }
  .acts button {
    font: inherit;
    padding: 5px 12px;
    border-radius: 8px;
    border: 1px solid var(--border);
    background: var(--hover);
    color: var(--text);
    cursor: pointer;
  }
  @media (max-width: 700px) {
    .why {
      left: 8px;
      right: 8px;
      bottom: 64px;
      width: auto;
      max-width: none;
    }
  }
  .top {
    display: flex;
    align-items: center;
    gap: 6px;
  }
  .ago {
    font-size: 0.64rem;
    opacity: 0.85;
    white-space: nowrap;
    font-variant-numeric: tabular-nums;
  }
  .bad .txt {
    color: #f85149;
  }
  :global(html.light) .bad .txt {
    color: #bf2727; /* 4.5:1+ on the light rail */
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
