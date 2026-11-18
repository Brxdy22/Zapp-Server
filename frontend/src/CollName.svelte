<script>
  // Name of a channel collection (new or rename), lazy chunk with its strings ('chancoll'). Web and TV: one text
  // field (TV: OK opens the on-screen keyboard, like every TV text field, tvnav.js) plus suggested names so a
  // remote needs no typing at all. Save checks like the server (chancoll.js nameErr); a server refusal shows here
  // and the dialog stays. Esc / TV Back / Cancel closes; focus goes back where it was.
  import { onMount } from 'svelte';
  import { t } from './i18n.svelte.js';
  import { D } from './data.svelte.js';
  import { TV } from './tv.js';
  import { nameErr, cleanName, suggestions, SUGGEST, MAX_NAME } from './chancoll.js';

  let { value = '', but = null, onsave, oncancel } = $props();
  // svelte-ignore state_referenced_locally (start value; the dialog is made fresh per open)
  let name = $state(value);
  let err = $state('');
  let busy = $state(false);
  let dlg;
  const sug = $derived(but == null ? suggestions(SUGGEST.map((k) => t(`chancoll.sug.${k}`)), D.colls) : []);

  async function save(v = name) {
    if (busy) return;
    const e = nameErr(v, D.colls, but);
    if (e) return (err = e);
    busy = true;
    try {
      err = (await onsave(cleanName(v))) || '';
    } finally {
      busy = false;
    }
  }
  function key(e) {
    if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      oncancel();
    } else if (e.key === 'Enter' && e.target.tagName === 'INPUT') {
      e.preventDefault();
      save();
    }
  }
  onMount(() => {
    const back = document.activeElement;
    // TV: the first suggestion (no keyboard pops up); web: the field
    ((TV && dlg?.querySelector('.sug button')) || dlg?.querySelector('input'))?.focus({ preventScroll: true });
    return () => back?.isConnected && back.focus?.({ preventScroll: true });
  });
</script>

<!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions (Esc closes; backdrop click is a mouse extra) -->
<div class="back" onclick={(e) => e.target === e.currentTarget && oncancel()}>
  <div class="dlg" role="dialog" aria-modal="true" aria-labelledby="cn-h" tabindex="-1" bind:this={dlg} onkeydown={key}>
    <h2 id="cn-h">{t(but == null ? 'chancoll.new' : 'chancoll.rename')}</h2>
    {#if sug.length}
      <div class="sug" role="group" aria-label={t('chancoll.suggest')}>
        {#each sug as s (s)}<button type="button" onclick={() => save(s)} aria-disabled={busy}>{s}</button>{/each}
      </div>
    {/if}
    <input type="text" bind:value={name} maxlength={MAX_NAME + 8} placeholder={t('chancoll.name')} aria-label={t('chancoll.name')}
      oninput={() => (err = '')} />
    {#if err}<p class="bad" role="alert">{t(`chancoll.err.${err}`)}</p>{/if}
    <div class="acts">
      <button type="button" class="pri" onclick={() => save()} aria-disabled={busy}>{t('chancoll.save')}</button>
      <button type="button" onclick={oncancel}>{t('common.cancel')}</button>
    </div>
  </div>
</div>

<style>
  .back {
    position: fixed;
    inset: 0;
    z-index: 1000;
    display: grid;
    place-items: center;
    padding: 16px;
    background: rgba(0, 0, 0, 0.55);
  }
  .dlg {
    width: min(440px, 100%);
    box-sizing: border-box;
    display: flex;
    flex-direction: column;
    gap: 12px;
    padding: 18px 20px;
    border: 1px solid var(--border);
    border-radius: 12px;
    background: var(--panel);
    color: var(--text);
    box-shadow: 0 18px 50px rgba(0, 0, 0, 0.45);
  }
  .dlg:focus {
    outline: none;
  }
  h2 {
    margin: 0;
    font-size: 18px;
  }
  .sug,
  .acts {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
  }
  input {
    font: inherit;
    padding: 8px 10px;
    color: var(--text);
    background: var(--bg);
    border: 1px solid var(--border);
    border-radius: var(--radius);
  }
  button {
    padding: 6px 14px;
    font: inherit;
    color: var(--text);
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 999px;
    cursor: pointer;
  }
  button:focus-visible,
  button:focus {
    outline: 2px solid var(--accent);
    outline-offset: 1px;
  }
  .pri {
    background: var(--accent);
    border-color: var(--accent);
    color: var(--on-accent);
  }
  .bad {
    margin: 0;
    color: var(--danger, #e66);
  }
</style>
