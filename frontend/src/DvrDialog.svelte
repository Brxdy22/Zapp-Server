<script>
  // dev97 DVR consent dialogs (lazy chunk, strings 'dvr'; App mounts it while DV.dlg is set, one at a time).
  // conflict: "N recordings already at that time on this source. Record anyway?" - default focus Cancel.
  // ask (T-90 s slot ask): "Recording X needs a slot: Allow (stops <channel>) / Skip" - default focus Skip, a visible
  // 60 s countdown; running out closes it and sends NOTHING (the server skips by itself): never auto-allows.
  // Esc / TV Back = the safe choice (Cancel / Skip). aria-modal: the TV D-pad stays inside (tvnav.js).
  // dev101 S6 (TV): GoBack / BrowserBack keys = Back too, Tab stays inside, a held OK that opened it never
  // presses a button (key repeat), 10-foot type (countdown big), focus back where it was (else the page's spot).
  import { onMount } from 'svelte';
  // dev103 S7 series: "Record series" (title, New episodes only (default) / All, a live preview: count + next 3
  // shows from the guide; Cancel default, Create) and "Stop recording series" (also remove upcoming: on). The
  // player opens it with no title: the preview answers with the show on air now.
  import { t, tp, locale } from './i18n.svelte.js';
  // dev104 S8 disk: "Only X GB free (minimum Y). Record anyway?" - Cancel default, Back = Cancel; Record anyway
  // re-sends the same recording / series rule with confirm_disk (a slot conflict can still ask after it).
  import { DV, closeDlg, recordAnyway, answerAsk, record } from './dvr.svelte.js';
  import { previewRule, createRule, deleteRule } from './dvrrules.js';
  import { seriesInit, seriesStep, seriesCan } from './dvrseries.js';
  import { dlgInit, dlgStep, conflictText } from './dvrcore.js';

  const d = DV.dlg;
  let st = $state(d.kind === 'series' ? seriesInit(d.data) : dlgInit(d.kind, d.data, Date.now()));
  let dlg;
  const ct = d.kind === 'conflict' ? conflictText(d.data.conflict) : null;
  const SER = d.kind === 'series';
  const STOP = SER && !!d.data.stop;

  function finish(choice) {
    st = (SER ? seriesStep : dlgStep)(st, choice === 'close' ? 'close' : 'answer', choice);
    if (!st.done) return;
    closeDlg();
    if (d.kind === 'conflict') {
      if (st.done === 'record') recordAnyway(d.data.body);
    } else if (d.kind === 'disk') {
      if (st.done === 'record')
        d.data.rule ? createRule({ ...d.data.rule, confirm_disk: true }) : record({ ...d.data.body, title: d.data.title, confirm_disk: true });
    } else if (SER) {
      if (st.done === 'create') createRule({ title: st.title, title_mode: 'exact', mode: st.mode, ch: d.data.ch });
      else if (st.done === 'stop') deleteRule(d.data.stop.id, st.upcoming);
    } else if (st.done === 'allow' || st.done === 'skip') answerAsk(d.data, st.done);
  }

  // preview: one POST on open and per mode change (latest answer wins); nothing while the dialog is closed
  let pseq = 0;
  async function preview() {
    const my = ++pseq;
    const body = { mode: st.mode, title_mode: 'exact', ch: d.data.ch };
    if (st.title) body.title = st.title;
    const r = await previewRule(body);
    if (my !== pseq || st.done) return;
    if (r.ok) st = seriesStep(st, 'preview', r.d);
    else if (r.status === 404 && r.d && 'title' in r.d) st = seriesStep(st, 'preview', { none: true, count: 0, next: [] });
    else st = seriesStep(st, 'preview', { error: r.d?.error || (r.status ? `HTTP ${r.status}` : '-'), count: 0, next: [] });
  }
  function pickMode(m) {
    if (m === st.mode) return;
    st = seriesStep(st, 'mode', m);
    preview();
  }
  const fmt = new Intl.DateTimeFormat(locale(), { weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
  const when = (x) => fmt.format(new Date(x.start * 1000));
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
    if (SER && !STOP) preview();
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
    {:else if d.kind === 'disk'}
      <h2 id="dv-h">{t('dvr.disk.title')}</h2>
      <p id="dv-p">{t('dvr.disk.text', { free: d.data.free, min: d.data.min })}</p>
      {#if d.data.title || d.data.rule?.title}<p class="sub">{d.data.title || d.data.rule.title}</p>{/if}
      <div class="acts">
        <button type="button" data-k="cancel" onclick={() => finish('cancel')}>{t('common.cancel')}</button>
        <button type="button" data-k="record" class="warn" onclick={() => finish('record')}>{t('dvr.recordAnyway')}</button>
      </div>
    {:else if SER && STOP}
      <h2 id="dv-h">{t('dvr.series.stopTitle')}</h2>
      <p id="dv-p">{t('dvr.series.stopText', { title: st.title })}</p>
      <button type="button" class="chk" role="checkbox" aria-checked={st.upcoming} data-k="upcoming" onclick={() => (st = seriesStep(st, 'upcoming'))}>
        <i aria-hidden="true">{st.upcoming ? '✓' : ''}</i>{t('dvr.series.upcoming')}
      </button>
      <div class="acts">
        <button type="button" data-k="cancel" onclick={() => finish('cancel')}>{t('common.cancel')}</button>
        <button type="button" data-k="stop" class="warn" onclick={() => finish('stop')}>{t('dvr.series.stop')}</button>
      </div>
    {:else if SER}
      <h2 id="dv-h">{t('dvr.series.title')}</h2>
      <p class="name">{st.title || (st.prev ? '' : '…')}{d.data.channel ? ` · ${d.data.channel}` : ''}</p>
      <div class="modes" role="radiogroup" aria-label={t('dvr.series.title')}>
        <button type="button" role="radio" aria-checked={st.mode === 'new'} data-k="new" onclick={() => pickMode('new')}>{t('dvr.series.new')}</button>
        <button type="button" role="radio" aria-checked={st.mode === 'all'} data-k="all" onclick={() => pickMode('all')}>{t('dvr.series.all')}</button>
      </div>
      <p id="dv-p" class="sub" aria-live="polite">
        {#if !st.prev}{t('dvr.series.looking')}
        {:else if st.prev.none}{t('dvr.series.noTitle')}
        {:else if st.prev.error}{t('dvr.series.failed', { error: st.prev.error })}
        {:else if st.prev.epg === false}{t('dvr.series.noEpg')}
        {:else if !st.prev.count}{t('dvr.series.none')}
        {:else if st.prev.more}{t('dvr.series.countMore', { n: st.prev.count })}
        {:else}{tp('dvr.series.count', st.prev.count, { n: st.prev.count })}{/if}
      </p>
      {#if st.prev?.next?.length}
        <ul class="next">
          {#each st.prev.next as x (x.start)}<li><b>{when(x)}</b> {x.sub || x.title}</li>{/each}
        </ul>
      {/if}
      <div class="acts">
        <button type="button" data-k="cancel" onclick={() => finish('cancel')}>{t('common.cancel')}</button>
        <button type="button" data-k="create" class="go" aria-disabled={!seriesCan(st)} onclick={() => finish('create')}>{t('dvr.series.create')}</button>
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
  button.go {
    border-color: var(--accent);
  }
  button[aria-disabled='true'] {
    opacity: 0.5;
    cursor: default;
  }
  .name {
    font-weight: 600;
  }
  .modes {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
  }
  .modes button[aria-checked='true'] {
    background: var(--accent);
    color: var(--on-accent, #fff);
    border-color: transparent;
  }
  .next {
    margin: 0;
    padding-left: 18px;
    font-size: 0.9em;
  }
  .next li {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .chk {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    align-self: flex-start;
    border-radius: 8px;
  }
  .chk i {
    display: inline-grid;
    place-items: center;
    width: 1.1em;
    height: 1.1em;
    border: 1px solid var(--border);
    border-radius: 4px;
    font-style: normal;
    font-size: 0.85em;
  }
  button:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 2px;
  }
</style>
