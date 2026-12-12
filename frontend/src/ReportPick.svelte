<script>
  // dev139 "Report a problem" picker (own lazy chunk with report.js; App.svelte mounts it while RP.ch is set).
  // Five kinds: one press sends (TV: hold OK > Report a problem > kind = 2 presses after the hold). Web, not a
  // kid profile: an optional short note above the kinds. Toast "Thanks, sent"; the POST is fire-and-forget.
  // Keys stop here like ActMenu: Up / Down / Home / End move, OK picks, Esc / Back closes and gives focus back
  // (RP.back: the guide grid, the live tile, the TV channel list). aria-modal: tvnav.js keeps the D-pad inside.
  import { onMount, tick } from 'svelte';
  import { t } from './i18n.svelte.js';
  import { TV } from './tv.js';
  import { kidOf } from './profiles.svelte.js';
  import { fsHost } from './dvr.svelte.js';
  import { menuMove } from './vodfilter.js';
  import { RP, closeReport } from './reportopen.svelte.js';
  import { KINDS, NOTE_MAX, noteOk } from './report-core.js';
  import { send } from './report.js';

  const ch = RP.ch;
  const back = RP.back;
  const kid = !!kidOf();
  const withNote = noteOk({ tv: TV, kid });
  let note = $state('');
  let box = $state();

  function close(refocus = true) {
    closeReport();
    if (refocus && back?.isConnected) back.focus({ preventScroll: true });
  }
  function pick(kind) {
    send(ch, kind, { note, tv: TV, kid });
    close();
  }
  onMount(() => {
    tick().then(() => box?.querySelector('.k')?.focus({ preventScroll: true }));
  });
  function key(e) {
    e.stopPropagation();
    if (e.key === 'Escape' || e.key === 'GoBack' || e.key === 'BrowserBack') {
      e.preventDefault();
      return close();
    }
    if (e.target?.tagName === 'INPUT') return; // the note keeps its own keys
    if (e.key === 'Enter' && e.repeat) return e.preventDefault(); // the held OK that opened the menu
    if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') return e.preventDefault();
    const els = [...box.querySelectorAll('button')];
    const j = menuMove(e.key, els.indexOf(document.activeElement), els.length);
    if (j < 0) return;
    e.preventDefault();
    els[j].focus();
  }
  const outside = (e) => box && !box.contains(e.target) && close(false);
</script>

<svelte:window onpointerdown={outside} />

<div class="rpk" use:fsHost>
  <div class="box" role="dialog" aria-modal="true" aria-labelledby="rpk-h" tabindex="-1" bind:this={box} onkeydown={key}>
    <h2 id="rpk-h">{t('report.title')}</h2>
    <p class="ch">{ch.number != null ? `${ch.number} ` : ''}{ch.name}</p>
    {#if withNote}
      <input
        type="text"
        maxlength={NOTE_MAX}
        bind:value={note}
        placeholder={t('report.notePh')}
        aria-label={t('report.note')}
        autocomplete="off"
      />
    {/if}
    <div class="ks" role="group" aria-label={t('report.pick')}>
      {#each KINDS as k (k)}
        <button type="button" class="k" onclick={() => pick(k)}>{t(`report.kind.${k}`)}</button>
      {/each}
    </div>
    <button type="button" class="cancel" onclick={() => close()}>{t('common.cancel')}</button>
  </div>
</div>

<style>
  .rpk {
    position: fixed;
    inset: 0;
    z-index: 1000; /* over ActMenu (70, TV 130), the TV full-screen player (100) and its channel list, like DvrDialog */
    display: flex;
    align-items: center;
    justify-content: center;
    background: rgba(0, 0, 0, 0.55);
  }
  .box {
    box-sizing: border-box;
    width: min(340px, calc(100vw - 32px));
    max-height: calc(100vh - 32px);
    overflow-y: auto;
    padding: 14px;
    border-radius: 14px;
    border: 1px solid var(--border);
    background: var(--panel);
    color: var(--text);
    display: flex;
    flex-direction: column;
    gap: 6px;
  }
  h2 {
    margin: 0;
    font-size: 1rem;
  }
  .ch {
    margin: 0 0 4px;
    color: var(--muted);
    font-size: 0.86rem;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  input {
    box-sizing: border-box;
    width: 100%;
    padding: 7px 10px;
    border-radius: 9px;
    border: 1px solid var(--border);
    background: var(--surface);
    color: inherit;
    font: inherit;
    font-size: 0.86rem;
    margin-bottom: 4px;
  }
  .ks {
    display: flex;
    flex-direction: column;
    gap: 2px;
  }
  button {
    display: block;
    width: 100%;
    min-height: 36px;
    padding: 7px 12px;
    border: none;
    border-radius: 9px;
    background: transparent;
    color: inherit;
    font: inherit;
    font-size: 0.9rem;
    text-align: left;
    cursor: pointer;
  }
  button:hover {
    background: var(--hover);
  }
  button:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: -2px;
  }
  .cancel {
    margin-top: 4px;
    color: var(--muted);
  }
</style>
