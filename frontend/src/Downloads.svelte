<script>
  // My Zapp: the downloads row (own lazy chunk). Hidden when empty or the server's cache is off.
  import { DL, watchDl, dlItems, dlLabel } from './dl.svelte.js';
  import { openActs } from './watch.svelte.js';
  import { play } from './vod.svelte.js';
  import { t } from './i18n.svelte.js';

  $effect(() => watchDl());

  function pick(e, x) {
    const el = e.currentTarget;
    openActs(el, [{ label: t('title.play'), run: () => play(x.kind, x.id) }, ...dlItems(x.kind, x.id)], el);
  }
</script>

{#if DL.enabled && DL.items.length}
  <section>
    <h3>{t('title.dlRow')}</h3>
    <div class="row" data-nav-list>
      {#each DL.items as x (x.kind + x.id)}
        <button onclick={(e) => pick(e, x)} aria-haspopup="menu">
          <span class="n">{x.name}</span>
          <span class="muted">{dlLabel(x)}</span>
        </button>
      {/each}
    </div>
    {#if DL.msg}<p class="muted" role="status">{DL.msg}</p>{/if}
  </section>
{/if}

<style>
  .row {
    display: flex;
    flex-wrap: wrap;
    gap: 10px;
  }
  button {
    display: flex;
    flex-direction: column;
    gap: 4px;
    width: 220px;
    padding: 12px;
    text-align: left;
  }
  .n {
    overflow: hidden;
    white-space: nowrap;
    text-overflow: ellipsis;
  }
</style>
