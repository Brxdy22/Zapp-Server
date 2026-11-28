<script>
  // dev97 DVR consent dialogs (lazy chunk, strings 'dvr'; App mounts it while DV.dlg is set, one at a time).
  // conflict: "N recordings already at that time on this source. Record anyway?" - default focus Cancel.
  // ask (T-90 s slot ask): "Recording X needs a slot: Allow (stops <channel>) / Skip" - default focus Skip, a visible
  // 60 s countdown; running out closes it and sends NOTHING (the server skips by itself): never auto-allows.
  // Esc / TV Back = the safe choice (Cancel / Skip). aria-modal: the TV D-pad stays inside (tvnav.js).
  // dev101 S6 (TV): GoBack / BrowserBack keys = Back too, Tab stays inside, a held OK that opened it never
  // presses a button (key repeat), 10-foot type (countdown big), focus back where it was (else the page's spot).
  import { onMount } from 'svelte';
  import { t, tp } from './i18n.svelte.js';
  import { DV, closeDlg, recordAnyway, answerAsk } from './dvr.svelte.js';
  import { dlgInit, dlgStep, conflictText } from './dvrcore.js';

  const d = DV.dlg;
  let st = $state(dlgInit(d.kind, d.data, Date.now()));
  let dlg;
  const ct = d.kind === 'conflict' ? conflictText(d.data.conflict) : null;

  function finish(choice) {
    st = dlgStep(st, choice === 'close' ? 'close' : 'answer', choice);
    if (!st.done) return;
    closeDlg();
    if (d.kind === 'conflict') {
      if (st.done === 'record') recordAnyway(d.data.body);
    } else if (st.done === 'allow' || st.done === 'skip') answerAsk(d.data, st.done);
  }
  function key(e) {
    if (e.key === 'Enter' && e.repeat) return e.preventDefault(); // a held OK (TV) never answers by itself
    if (e.key === 'Escape' || e.key === 'GoBack' || e.key === 'BrowserBack') {
      e.preventDefault();
      e.stopPropagation();
      finish('close');
    } else if (e.key === 'ArrowLeft' || e.key === 'ArrowRight' || e.key === 'ArrowUp' || e.key === 'ArrowDown' || e.key === 'Tab') {
      // two buttons: the D-pad flips between them, never leaves the dialog
      const bs = [...dlg.querySelectorAll('button')];
      const j = bs.indexOf(document.activeElement);
      e.preventDefault();
      e.stopPropagation();
      const prev = e.key === 'ArrowLeft' || e.key === 'ArrowUp' || (e.key === 'Tab' && e.shiftKey);
      bs[(Math.max(j, 0) + (j < 0 ? 0 : prev ? bs.length - 1 : 1)) % bs.length]?.focus();
    }
  }
  onMount(() => {
    const back = document.activeElement;
    dlg?.querySelector(`[data-k="${st.focus}"]`)?.focus({ preventScroll: true });
    let iv = 0;
    if (d.kind === 'ask')
      iv = setInterval(() => {
        st = dlgStep(st, 'tick', Date.now());
        if (st.done === 'timeout') closeDlg(); // no answer sent: the server skips (start moved back)
      }, 1000);
    return () => {
      clearInterval(iv);
      if (back?.isConnected) back.focus?.({ preventScroll: true });
    };
  });
</script>

<div class="back">
  <div class="dlg" role="alertdialog" aria-modal="true" aria-labelledby="dv-h" aria-describedby="dv-p" tabindex="-1" bind:this={dlg} onkeydown={key}>
    {#if d.kind === 'conflict'}
      <h2 id="dv-h">{t('dvr.conflictTitle')}</h2>
      <p id="dv-p">{ct.kind === 'recs' ? tp('dvr.conflictRecs', ct.n, { n: ct.n }) : t('dvr.conflictFull', { n: ct.n })}</p>
      {#if d.data.title}<p class="sub">{d.data.title}</p>{/if}
      <div class="acts">
        <button type="button" data-k="cancel" onclick={() => finish('cancel')}>{t('common.cancel')}</button>
        <button type="button" data-k="record" class="warn" onclick={() => finish('record')}>{t('dvr.recordAnyway')}</button>
      </div>
    {:else}
      <h2 id="dv-h">{t('dvr.askTitle', { title: d.data.title || '' })}</h2>
      <p id="dv-p">{t('dvr.askText', { channel: d.data.victim_channel || '', rec: d.data.channel || '' })}</p>
      <p class="count" aria-live="off">{t('dvr.askLeft', { n: st.left })}</p>
      <div class="acts">
        <button type="button" data-k="skip" onclick={() => finish('skip')}>{t('dvr.skip')}</button>
        <button type="button" data-k="allow" class="warn" onclick={() => finish('allow')}>{t('dvr.allow', { channel: d.data.victim_channel || '' })}</button>
      </div>
    {/if}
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
    width: min(460px, 100%);
    box-sizing: border-box;
    display: flex;
    flex-direction: column;
    gap: 10px;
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
  .sub,
  .count {
    color: var(--muted, #9aa0a6);
    font-size: 0.9em;
  }
  .count {
    font-variant-numeric: tabular-nums;
  }
  /* dev101 TV (10 ft): bigger type, countdown easy to read, buttons big targets for the focus ring */
  :global(html.tv) .dlg {
    width: min(640px, 100%);
    padding: 26px 30px;
    font-size: 1.15rem;
  }
  :global(html.tv) h2 {
    font-size: 1.45rem;
  }
  :global(html.tv) .count {
    font-size: 1.6rem;
    font-weight: 700;
    color: var(--text);
  }
  :global(html.tv) button {
    font-size: 1.1rem;
    padding: 10px 24px;
  }
  .acts {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    margin-top: 4px;
  }
  button {
    padding: 7px 16px;
    font: inherit;
    color: var(--text);
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 999px;
    cursor: pointer;
  }
  button.warn {
    border-color: #c0392b;
  }
  button:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 2px;
  }
</style>
