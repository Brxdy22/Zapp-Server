<script>
  // Player > Source (lazy chunk, loaded once the title's info is in: never on the start path). Shows only
  // when the title sits at two or more providers. Auto = Settings > Providers order, then best; a pick is
  // kept for this title until Auto or a restart. Shift+P (player) opens it; arrows/Home/End move,
  // Enter/Space pick, Esc closes. The list is one small GET, a second after the player shows.
  import { tick } from 'svelte';
  import { t } from './i18n.svelte.js';
  import { list, pick, nextIndex } from './sources.js';

  let { base, acct = null, open = $bindable(false), onswitch } = $props();

  let d = $state(null); // {sources, current, pick}
  let busy = $state(false);
  let msg = $state('');
  let menu = $state();
  let btn = $state();

  async function load() {
    try {
      d = await list(base);
    } catch {
      d = null;
    }
  }
  $effect(() => {
    const tm = setTimeout(load, 1000);
    return () => clearTimeout(tm);
  });

  const many = $derived((d?.sources?.length ?? 0) > 1);
  const cur = $derived(acct ?? d?.current ?? null);
  const curName = $derived(d?.sources?.find((s) => s.account === cur)?.name ?? '');

  // items: Auto + each source
  const items = $derived(d ? [{ account: null }, ...d.sources] : []);
  const isOn = (s) => (s.account === null ? d?.pick == null : d?.pick === s.account);

  $effect(() => {
    if (!open) return;
    if (!d) load();
    tick().then(() => {
      const el = menu?.querySelector('[aria-checked="true"]') || menu?.querySelector('[role="menuitemradio"]');
      el?.focus();
    });
  });

  async function choose(s) {
    if (busy) return;
    busy = true;
    msg = '';
    try {
      d = await pick(base, s.account);
      open = false;
      btn?.focus();
      onswitch?.();
    } catch (e) {
      msg = t('providers.error', { error: e.message || e });
    } finally {
      busy = false;
    }
  }

  function menuKey(e) {
    if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      open = false;
      btn?.focus();
      return;
    }
    const els = [...menu.querySelectorAll('[role="menuitemradio"]')];
    const j = nextIndex(e.key, els.indexOf(document.activeElement), els.length);
    if (j < 0) return;
    e.preventDefault();
    e.stopPropagation();
    els[j].focus();
  }

  function outside(e) {
    if (open && menu && !menu.contains(e.target) && !btn?.contains(e.target)) open = false;
  }
</script>

<svelte:window onpointerdown={outside} />

{#if many}
  <span class="sp">
    <button
      bind:this={btn}
      class="b"
      aria-haspopup="menu"
      aria-expanded={open}
      title={t('providers.buttonTitle')}
      onclick={() => (open = !open)}
    >
      {t('providers.button')}{curName ? `: ${curName}` : ''}
    </button>
    {#if open}
      <!-- svelte-ignore a11y_interactive_supports_focus -->
      <div class="m" role="menu" tabindex="-1" aria-label={t('providers.menu')} bind:this={menu} onkeydown={menuKey}>
        {#each items as s (s.account ?? 'auto')}
          <button
            role="menuitemradio"
            aria-checked={isOn(s)}
            class:on={isOn(s)}
            disabled={busy}
            onclick={() => choose(s)}
          >
            <span class="dot" aria-hidden="true">{isOn(s) ? '●' : ''}</span>
            {#if s.account === null}
              <span class="nm">{t('providers.auto')}</span>
              <small>{t('providers.autoHint')}</small>
            {:else}
              <span class="nm">{s.name}</span>
              <small>
                {[s.ext, s.quality, s.account === cur ? t('providers.playing') : '', s.failed ? t('providers.failed') : '']
                  .filter(Boolean)
                  .join(' · ')}
              </small>
            {/if}
          </button>
        {/each}
        {#if msg}<p role="status">{msg}</p>{/if}
      </div>
    {/if}
  </span>
{/if}

<style>
  .sp {
    position: relative;
  }
  button {
    background: rgba(255, 255, 255, 0.12);
    color: #fff;
    border: 0;
    border-radius: 8px;
    padding: 6px 10px;
    font: inherit;
    font-size: 0.85rem;
    cursor: pointer;
  }
  button:hover:not(:disabled) {
    background: rgba(255, 255, 255, 0.24);
  }
  .b {
    max-width: 16em;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .m {
    position: absolute;
    top: calc(100% + 6px);
    left: 0;
    z-index: 5;
    min-width: 220px;
    max-width: min(320px, calc(100vw - 32px));
    max-height: 60vh;
    overflow-y: auto;
    display: flex;
    flex-direction: column;
    gap: 2px;
    padding: 6px;
    background: rgba(20, 20, 20, 0.96);
    border: 1px solid rgba(255, 255, 255, 0.18);
    border-radius: 10px;
    box-shadow: 0 8px 24px rgba(0, 0, 0, 0.5);
  }
  .m button {
    display: grid;
    grid-template-columns: 1.1em 1fr;
    align-items: baseline;
    text-align: left;
    background: transparent;
    column-gap: 6px;
  }
  .m button:focus-visible {
    outline: 2px solid var(--accent, #fff);
    outline-offset: -2px;
  }
  .m button.on {
    background: rgba(255, 255, 255, 0.1);
  }
  .nm {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  small {
    grid-column: 2;
    opacity: 0.65;
    font-size: 0.72rem;
  }
  .dot {
    font-size: 0.6rem;
  }
  p {
    margin: 4px 6px;
    font-size: 0.75rem;
    color: #ff8a80;
  }
</style>
