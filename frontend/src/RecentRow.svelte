<script>
  // Live page: recently watched channels (lazy chunk, shown once there is a recent channel that is not
  // playing now). One tab stop; arrow keys move between chips; Enter / click plays.
  import { t } from './i18n.svelte.js';
  import { P } from './player.svelte.js';
  import { goChannel, shownRecent } from './recent.svelte.js';
  import { rowStep } from './rowstep.js';

  const SHOW = 8;
  const items = $derived(shownRecent().filter((c) => c.id !== P.ch?.id).slice(0, SHOW));
  let focusI = $state(0);
  const hide = (e) => (e.currentTarget.style.visibility = 'hidden');

  // Left at the first chip / Right at the last: key not used, tvnav moves on (Left -> the rail)
  function key(e) {
    const j = rowStep(e.key, Math.min(focusI, items.length - 1), items.length);
    if (j < 0) return;
    e.preventDefault();
    focusI = j;
    e.currentTarget.querySelectorAll('button')[j]?.focus();
  }
</script>

{#if items.length}
  <!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
  <div class="recent" role="toolbar" aria-label={t('recent.aria')} onkeydown={key} tabindex="-1">
    <span class="lbl" aria-hidden="true">{t('recent.title')}</span>
    {#each items as c, i (c.id)}
      <button
        class="rc"
        tabindex={i === Math.min(focusI, items.length - 1) ? 0 : -1}
        title={t('recent.play', { name: c.name })}
        onfocus={() => (focusI = i)}
        onclick={() => goChannel(c)}
      >
        {#if c.logo_id}<img src={`/api/logo/${c.logo_id}`} alt="" loading="lazy" decoding="async" onerror={hide} />{/if}
        <span>{c.name}</span>
      </button>
    {/each}
  </div>
{/if}

<style>
  .recent {
    display: flex;
    align-items: center;
    gap: 6px;
    overflow-x: auto;
    scrollbar-width: none;
    padding: 2px 0 6px;
    outline: none;
  }
  .recent::-webkit-scrollbar {
    display: none;
  }
  .lbl {
    flex: none;
    font-size: 0.75rem;
    letter-spacing: 0.06em;
    text-transform: uppercase;
    color: var(--muted);
    margin-right: 2px;
  }
  .rc {
    flex: none;
    display: inline-flex;
    align-items: center;
    gap: 6px;
    max-width: 200px;
    padding: 3px 12px 3px 4px;
    font: inherit;
    font-size: 0.85rem;
    color: var(--text);
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 999px;
    cursor: pointer;
  }
  .rc:hover {
    background: var(--hover);
  }
  .rc:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 1px;
  }
  img {
    width: 22px;
    height: 22px;
    object-fit: contain;
    border-radius: 4px;
  }
  span {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
</style>
