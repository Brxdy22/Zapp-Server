<script>
  // Catalog sub tab for one streaming service (#/dashboard/svc/<name>): its billboard, Latest and Popular
  // rows, full width, plus links into the Movies / Series pages filtered by the service's category.
  // Fetches only its own shelves (svc:<name>:hero|new|pop|g:<Genre>, genre rows lazy per Shelf, shared Shelf page cache: switching back and
  // forth refetches nothing). Boxes in a per-service Layout (boxes.svelte.js), no poll.
  import SvcBillboard from './SvcBillboard.svelte';
  import Shelf from './Shelf.svelte';
  import BoxGrid from './BoxGrid.svelte';
  import { t } from './i18n.svelte.js';

  let { L, name, info = null } = $props();

  const q = (n) => new URLSearchParams({ c: n }).toString();
  const n = (v) => (Number(v) > 0 ? Number(v).toLocaleString() : '');
  const all = (s) => `#/dashboard/svc/${encodeURIComponent(name)}/all/${s}`;
</script>

{#key name}
  <div class="svc">
    <BoxGrid {L} body={box} head={boxHead} />
  </div>
{/key}

{#snippet boxHead(id)}
  {#if id === 'new' || id === 'pop'}<a class="va" data-nav-skip href={all(id)}>{t('catalog.svc.viewAll')}</a>{/if}
{/snippet}

{#snippet box(id)}
  {#if id === 'hero'}
    <SvcBillboard {name} />
  {:else if id === 'browse'}
    {#if info?.movies || info?.series}
      <p class="browse">
        <span>{t('catalog.svc.allOn', { name })}</span>
        {#if info.movies}<a href={`#/movies?${q(name)}`}>{t('catalog.svc.movies', { n: n(info.movies) })}</a>{/if}
        {#if info.series}<a href={`#/series?${q(name)}`}>{t('catalog.svc.series', { n: n(info.series) })}</a>{/if}
      </p>
    {:else}<p class="browse">{t('catalog.svc.none')}</p>{/if}
  {:else if id === 'new'}
    <Shelf id={`svc:${name}:new`} />
  {:else if id === 'pop'}
    <Shelf id={`svc:${name}:pop`} />
  {:else if id.startsWith('g:')}
    <Shelf id={`svc:${name}:${id}`} />
  {/if}
{/snippet}

<style>
  .va {
    margin-left: auto;
    font-size: 13px;
    font-weight: 600;
    color: var(--accent);
    text-decoration: none;
  }
  .va:hover,
  .va:focus-visible {
    text-decoration: underline;
  }
  .browse {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px 10px;
    margin: 0 0 12px;
    font-size: 13px;
    color: var(--muted);
  }
  .browse a {
    padding: 4px 12px;
    border-radius: 999px;
    background: var(--hover);
    color: var(--text);
    font-weight: 600;
    text-decoration: none;
  }
  .browse a:hover,
  .browse a:focus-visible {
    background: var(--border);
  }
</style>
