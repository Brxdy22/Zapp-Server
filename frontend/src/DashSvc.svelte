<script>
  // Catalog sub tab for one streaming service (#/dashboard/svc/<name>): its billboard, Latest and Popular
  // rows, full width, plus links into the Movies / Series pages filtered by the service's category.
  // Fetches only its own shelves (svc:<name>:hero|new|pop, shared Shelf page cache: switching back and
  // forth refetches nothing). No layout, no poll, no other boxes.
  import SvcBillboard from './SvcBillboard.svelte';
  import Shelf from './Shelf.svelte';
  import Preview from './Preview.svelte';

  let { name, info = null } = $props();

  const q = (n) => new URLSearchParams({ c: n }).toString();
  const n = (v) => (Number(v) > 0 ? Number(v).toLocaleString() : '');
  const all = (s) => `#/dashboard/svc/${encodeURIComponent(name)}/all/${s}`;
</script>

{#key name}
  <div class="svc">
    <Preview />
    <SvcBillboard {name} />
    {#if info?.movies || info?.series}
      <p class="browse">
        <span>All on {name}:</span>
        {#if info.movies}<a href={`#/movies?${q(name)}`}>{n(info.movies)} movies</a>{/if}
        {#if info.series}<a href={`#/series?${q(name)}`}>{n(info.series)} series</a>{/if}
      </p>
    {/if}
    <Shelf id={`svc:${name}:new`} title="Latest" all={all('new')} preview />
    <Shelf id={`svc:${name}:pop`} title="Popular" all={all('pop')} preview />
  </div>
{/key}

<style>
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
