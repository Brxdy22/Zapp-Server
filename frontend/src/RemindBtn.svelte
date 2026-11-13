<script>
  // Guide details: "Remind me" toggle for a programme that has not started (lazy chunk).
  import { t } from './i18n.svelte.js';
  import { hasRem, toggleReminder } from './reminders.svelte.js';

  let { ch, prog } = $props();
  const on = $derived(hasRem(ch.id, prog.s));
</script>

<button class="remind" class:on aria-pressed={on} title={t('reminders.key') + ' (R)'} onclick={() => toggleReminder(ch, prog)}>
  <svg viewBox="0 0 24 24" aria-hidden="true"
    ><path d="M6 16V11a6 6 0 0 1 12 0v5l2 2H4zM10 20a2 2 0 0 0 4 0" />{#if on}<path d="M9 11l2 2 4-4" />{/if}</svg
  >
  {on ? t('reminders.on') : t('reminders.set')}
</button>

<style>
  .remind {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    margin-left: 6px;
    padding: 6px 12px;
    font: inherit;
    font-size: 0.85rem;
    color: var(--text);
    background: var(--block);
    border: 1px solid var(--border);
    border-radius: 8px;
    cursor: pointer;
  }
  .remind:hover {
    background: var(--block-hover);
  }
  .remind.on {
    border-color: var(--accent);
    color: var(--accent);
  }
  svg {
    width: 16px;
    height: 16px;
    fill: none;
    stroke: currentColor;
    stroke-width: 2;
    stroke-linecap: round;
    stroke-linejoin: round;
  }
</style>
