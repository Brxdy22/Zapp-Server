<script>
  // Settings > account health (admins, web only; lazy chunk, strings 'health'). One GET on open and on Refresh:
  // the server answers from memory (no provider request). Names, states and short fixed error texts only.
  import { t, locale } from './i18n.svelte.js';

  let rows = $state.raw(null); // null while loading
  let failed = $state(false);

  async function load() {
    failed = false;
    try {
      const r = await fetch('/api/vod/health');
      if (!r.ok) throw new Error(r.status);
      rows = (await r.json()).accounts ?? [];
    } catch {
      rows = rows ?? [];
      failed = true;
    }
  }
  load();

  const at = (s) => (s ? new Date(s * 1000).toLocaleString(locale(), { dateStyle: 'short', timeStyle: 'short' }) : '-');
</script>

<section>
  <h2>{t('health.title')}</h2>
  {#if rows === null}
    <p>{t('common.loading')}</p>
  {:else}
    {#if failed}<p role="alert">{t('health.failed')}</p>{/if}
    {#each rows as a (a.name)}
      <div class="row">
        <b>{a.name}</b>
        <span class="st {a.state}">{t(`health.state.${a.state}`)}</span>
        <small>{t('health.ok', { time: at(a.okAt) })}</small>
        {#if a.errorAt}<small>{t('health.error', { error: a.error, time: at(a.errorAt) })}</small>{/if}
      </div>
    {:else}
      <p>{t('health.none')}</p>
    {/each}
    <p><button onclick={load}>{t('health.refresh')}</button></p>
  {/if}
</section>

<style>
  /* same look as Settings.svelte cards (scoped styles) */
  section {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    padding: 4px 16px;
    margin-bottom: 18px;
  }
  h2 {
    margin: 12px 0 4px;
    font-size: 0.8rem;
    letter-spacing: 0.06em;
    text-transform: uppercase;
    color: var(--muted);
  }
  .row {
    display: flex;
    flex-wrap: wrap;
    align-items: baseline;
    gap: 4px 12px;
    padding: 8px 0;
    border-bottom: 1px solid var(--border);
  }
  small {
    color: var(--muted);
  }
  .st {
    font-weight: 600;
  }
  .st.slow {
    color: #e0a020;
  }
  .st.refused {
    color: #e5534b;
  }
</style>
