<script>
  // Settings > Dispatcharr sync > Details (dev77, lazy chunk: loaded only when opened). Each sync part with its
  // last check / last change, the VOD remap counts and pending titles. One GET /api/sync/parts when it opens,
  // again (at most every 10 s) when the status poll the page makes anyway shows a new check, and after Sync now
  // (POST: dwatch.sync, the same entry as Rebuild index). Nothing runs while it is closed.
  import { S as SY } from './data.svelte.js';
  import { t } from './i18n.svelte.js';
  import { partRows, remapLine } from './syncparts.js';

  let d = $state(null);
  let err = $state('');
  let busy = $state(false);
  let at = 0;
  let alive = true;

  async function load(method = 'GET') {
    at = Date.now();
    try {
      const r = await fetch('/api/sync/parts', { method });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const j = await r.json();
      if (alive) (d = j), (err = '');
    } catch (e) {
      if (alive) err = t('common.failed', { error: e.message || e });
    }
  }
  let timers = [];
  async function now() {
    if (busy) return;
    busy = true;
    await load('POST');
    busy = false;
    // accounts + VOD probe run in the background (~1 s): look again shortly
    timers.push(setTimeout(load, 2500), setTimeout(load, 8000));
  }
  $effect(() => {
    load();
    return () => {
      alive = false;
      timers.forEach(clearTimeout);
    };
  });
  // a new check in the status poll (already made by the page): fresh times, throttled
  $effect(() => {
    const c = SY.dw.checked;
    if (c && d && Date.now() - at > 10000) load();
  });

  const hm = (s) => new Date(s * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  const rows = $derived(d ? partRows(d, Date.now() / 1000) : []);
  const lines = $derived(d ? ['movie', 'series'].map((k) => remapLine(d, k)).filter(Boolean) : []);
  const when = (r) => (r.ago == null ? t('settings.dsync.never') : r.ago < 60 ? t('sync.ago_now') : r.ago < 3600
    ? t('sync.ago_min', { n: Math.floor(r.ago / 60) }) : hm(r.checked));
</script>

<div class="sp">
  {#if err}<p class="bad">{err}</p>{/if}
  {#if !d && !err}<p class="mut">{t('settings.dsync.loading')}</p>{/if}
  {#if d}
    <table>
      <thead>
        <tr><th>{t('settings.dsync.part')}</th><th>{t('settings.dsync.checked')}</th><th>{t('settings.dsync.changed')}</th></tr>
      </thead>
      <tbody>
        {#each rows as r (r.part)}
          <tr>
            <td>{t(`settings.dsync.p_${r.part}`)}{#if r.building}<small> · {t('settings.dsync.building')}</small>{/if}</td>
            <td>{when(r)}</td>
            <td>{r.changed ? hm(r.changed) : '–'}</td>
          </tr>
        {/each}
      </tbody>
    </table>
    {#each lines as l (l.kind)}
      <p class="mut">
        {t(`settings.dsync.remap_${l.kind}`, { moved: l.moved, pending: l.pending, total: l.total })}{l.at
          ? ` · ${t('settings.dsync.remapAt', { time: hm(l.at) })}` : ''}
      </p>
    {/each}
    {#if !lines.length}<p class="mut">{t('settings.dsync.remapNone')}</p>{/if}
    {#if d.state?.vod?.pending?.length}<p class="mut">{t('settings.dsync.settling')}</p>{/if}
  {/if}
  <div class="bar">
    <button class="btn" disabled={busy} onclick={now}>{t('settings.dsync.now')}</button>
  </div>
</div>

<style>
  .sp {
    padding: 4px 0 12px;
    flex-basis: 100%;
    min-width: 0;
  }
  table {
    width: 100%;
    border-collapse: collapse;
    font-size: 0.85rem;
    table-layout: fixed;
  }
  th {
    text-align: left;
    font-weight: 600;
    color: var(--muted);
    font-size: 0.75rem;
    padding: 4px 6px 4px 0;
  }
  td {
    padding: 5px 6px 5px 0;
    border-top: 1px solid var(--divider);
    overflow-wrap: anywhere;
  }
  th:first-child,
  td:first-child {
    width: 44%;
  }
  .mut {
    color: var(--muted);
    font-size: 0.8rem;
    margin: 8px 0 0;
  }
  .bad {
    color: #ff8a80;
    font-size: 0.8rem;
  }
  .bar {
    display: flex;
    justify-content: flex-end;
    margin-top: 10px;
  }
  .btn {
    background: var(--block);
    border: 1px solid var(--border);
    color: var(--text);
    font: inherit;
    font-size: 0.85rem;
    padding: 6px 14px;
    border-radius: 8px;
    cursor: pointer;
  }
  .btn:hover:not(:disabled) {
    background: var(--block-hover);
  }
  .btn:disabled {
    opacity: 0.5;
    cursor: default;
  }
</style>
