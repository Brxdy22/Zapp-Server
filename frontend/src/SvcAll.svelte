<script>
  // View all page of one streaming service row (#/dashboard/svc/<name>/all/<new|pop>): every title of the
  // service in that row's order as a virtual grid (Shelf grid virtual: only the rows near the viewport are
  // in the DOM, 60-card pages fetched for what is shown, shared Shelf page cache). Back returns to the
  // service tab (history back when we came from there, so nothing refetches).
  import Shelf from './Shelf.svelte';
  import { nav } from './vod.svelte.js';
  import { t } from './i18n.svelte.js';

  let { name, sort = 'new' } = $props();

  const LABEL = { new: 'catalog.svc.latest', pop: 'catalog.svc.popular' };
  const ON = { new: 'catalog.svc.latestOn', pop: 'catalog.svc.popularOn' };
  const tabHref = $derived(`#/dashboard/svc/${encodeURIComponent(name)}`);
  const allHref = (s) => `${tabHref}/all/${s}`;
  function goBack(e) {
    if (nav.prev === tabHref) {
      e.preventDefault();
      history.back();
    }
  }
</script>

<div class="svall">
  <div class="vh">
    <a class="bk" href={tabHref} onclick={goBack} aria-label={t('catalog.svc.back', { name })}>
      <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M15 5l-7 7 7 7" /></svg>
      {name}
    </a>
    <h1>{t(ON[sort] || ON.new, { name })}</h1>
    <nav class="sorts" aria-label={t('catalog.svc.rowAria')}>
      {#each ['new', 'pop'] as s (s)}
        <a href={allHref(s)} class:on={s === sort} aria-current={s === sort ? 'page' : undefined}>{t(LABEL[s])}</a>
      {/each}
    </nav>
  </div>
  {#key name + sort}
    <Shelf id={`svc:${name}:all${sort}`} grid virtual empty={t('catalog.svc.emptyOn', { name })} />
  {/key}
</div>

<style>
  .vh {
    display: flex;
    align-items: center;
    gap: 8px 16px;
    flex-wrap: wrap;
    margin: 0 0 14px;
  }
  h1 {
    margin: 0;
    font-size: 1.5rem;
  }
  .bk {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    font-size: 13px;
    font-weight: 600;
    color: var(--muted);
    text-decoration: none;
  }
  .bk:hover,
  .bk:focus-visible {
    color: var(--accent);
  }
  .bk svg {
    width: 16px;
    height: 16px;
    fill: none;
    stroke: currentColor;
    stroke-width: 2;
  }
  .sorts {
    display: flex;
    gap: 6px;
    margin-left: auto;
  }
  .sorts a {
    padding: 4px 12px;
    border-radius: 999px;
    background: var(--hover);
    color: var(--text);
    font-size: 13px;
    font-weight: 600;
    text-decoration: none;
  }
  .sorts a:hover,
  .sorts a:focus-visible {
    background: var(--border);
  }
  .sorts a.on {
    background: var(--text);
    color: var(--bg, #000);
  }
</style>
