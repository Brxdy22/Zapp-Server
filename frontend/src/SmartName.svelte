<script>
  // dev111 (F3): name of a smart home row (Save as home row from Refine, or Rename in Settings). Lazy chunk, strings
  // 'smart'. One text field prefilled with a name made from the filter, so a TV remote saves with no typing: TV
  // focus starts on Save (OK on the field opens the on-screen keyboard, tvnav.js). role=dialog aria-modal: tvnav
  // keeps the D-pad inside; Tab wraps here on the web. Esc / TV Back / Cancel closes; focus goes back where it was.
  import { onMount } from 'svelte';
  import { t } from './i18n.svelte.js';
  import { TV } from './tv.js';
  import { nameErr, cleanName, NAME_MAX } from './smartrows.js';
  import { rows } from './smartrows.svelte.js';

  let { value = '', but = null, onsave, oncancel } = $props();
  // svelte-ignore state_referenced_locally (start value; the dialog is made fresh per open)
  let name = $state(value);
  let err = $state('');
  let busy = $state(false);
  let dlg;

  async function save() {
    if (busy) return;
    const e = nameErr(name, rows(), but);
    if (e) return (err = e);
    busy = true;
    try {
      err = (await onsave(cleanName(name))) || '';
    } finally {
      busy = false;
    }
  }
  const focusable = () => [...(dlg?.querySelectorAll('input, button') || [])];
  function key(e) {
    if (e.key === 'Escape' || e.key === 'GoBack' || e.key === 'BrowserBack') {
      e.preventDefault();
      e.stopPropagation();
      oncancel();
    } else if (e.key === 'Enter' && e.target.tagName === 'INPUT') {
      e.preventDefault();
      save();
    } else if (e.key === 'Tab') {
      const f = focusable();
      const i = f.indexOf(document.activeElement);
      if (e.shiftKey ? i <= 0 : i === f.length - 1) {
        e.preventDefault();
        f[e.shiftKey ? f.length - 1 : 0]?.focus();
      }
    }
  }
  onMount(() => {
    const back = document.activeElement;
    (TV ? dlg?.querySelector('.pri') : dlg?.querySelector('input'))?.focus({ preventScroll: true });
    if (!TV) dlg?.querySelector('input')?.select();
    return () => back?.isConnected && back.focus?.({ preventScroll: true });
  });
</script>

<!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions (Esc closes; backdrop click is a mouse extra) -->
<div class="back" onclick={(e) => e.target === e.currentTarget && oncancel()}>
  <div class="dlg" role="dialog" aria-modal="true" aria-labelledby="sn-h" tabindex="-1" bind:this={dlg} onkeydown={key}>
    <h2 id="sn-h">{t(but == null ? 'smart.title' : 'smart.set.renameT')}</h2>
    {#if but == null}<p class="muted">{t('smart.hint')}</p>{/if}
    <input type="text" bind:value={name} maxlength={NAME_MAX + 8} placeholder={t('smart.name')} aria-label={t('smart.name')}
      oninput={() => (err = '')} />
    {#if err}<p class="bad" role="alert">{t(`smart.err.${err}`)}</p>{/if}
    <div class="acts">
      <button type="button" class="pri" onclick={save} aria-disabled={busy}>{t('smart.saveBtn')}</button>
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
  p {
    margin: 0;
  }
  .muted {
    color: var(--muted);
    font-size: 0.9em;
  }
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
    color: var(--danger, #e66);
  }
</style>
