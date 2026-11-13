<script>
  import { D, toggleFav } from './data.svelte.js';
  import { t } from './i18n.svelte.js';
  let { id } = $props();
  const on = $derived(D.favs.includes(id));
</script>

<button
  class="star"
  class:on
  onclick={(e) => {
    e.stopPropagation();
    toggleFav(id);
  }}
  aria-label={on ? t('guide.favOff') : t('guide.favOn')}
  aria-pressed={on}
>
  <svg viewBox="0 0 24 24" aria-hidden="true"
    ><path d="M12 3l2.7 5.6 6.1.9-4.4 4.3 1 6.1-5.4-2.9-5.4 2.9 1-6.1-4.4-4.3 6.1-.9z" /></svg
  >
</button>

<style>
  .star {
    flex: none;
    display: grid;
    place-items: center;
    width: 30px;
    height: 30px;
    padding: 0;
    color: var(--muted);
    background: none;
    border: 0;
    border-radius: 8px;
    cursor: pointer;
  }
  .star:hover {
    background: var(--hover);
  }
  .star.on {
    color: var(--accent);
  }
  svg {
    width: 16px;
    height: 16px;
    fill: none;
    stroke: currentColor;
    stroke-width: 1.8;
    stroke-linejoin: round;
  }
  .on svg {
    fill: currentColor;
  }
</style>
