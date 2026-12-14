<script>
  // dev140 "Live now" (lazy chunk, strings 'sports'): every game on now or starting within 30 min, from the
  // sports store (SP.ev, GET /api/sports/now; no fetch of its own). Opened by the guide pill (web + TV) and the
  // TV channel list's "Live now" group. Cards: league, Away @ Home, score, clock (pre: start time), channel.
  // OK / click = onplay(cid) (the guide's live play path; TV: full screen, native player). Esc / Back closes.
  // aria-modal: tvnav.js keeps the D-pad inside; arrows move between cards here (no per-frame work).
  import { onMount, tick } from 'svelte';
  import { t } from './i18n.svelte.js';
  import { SP, spOpen } from './spstate.svelte.js';
  import { liveList, matchup, scoreLine, cardKeys } from './sports-core.js';
  import { time } from './time.js';
  import { TV } from './tv.js';

  let { onplay, onclose } = $props();
  let box = $state();
  const list = $derived(cardKeys(liveList(SP.ev)));

  onMount(() => {
    const off = spOpen();
    tick().then(() => (box?.querySelector('.card') || box)?.focus({ preventScroll: true }));
    return off;
  });
  // nothing left (status lost 'sp', all games gone): close
  $effect(() => {
    if (!SP.has) onclose?.();
  });

  const when = (e) => (e.st === 'post' ? e.clk || t('guide.final') : e.st === 'in' ? e.clk || t('sports.live') : e.t > 0 ? t('sports.at', { t: time(e.t * 1000) }) : e.clk || '');
  const chText = (e) => [e.num, e.name].filter((x) => x != null && x !== '').join(' ');

  function key(e) {
    if (e.key === 'Escape' || e.key === 'GoBack' || e.key === 'BrowserBack') {
      e.preventDefault();
      e.stopPropagation();
      return onclose?.();
    }
    const d = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 }[e.key];
    if (!d) return;
    const els = [...box.querySelectorAll('.card, .x')];
    const i = els.indexOf(document.activeElement);
    const j = Math.max(0, Math.min(els.length - 1, i + d));
    e.preventDefault();
    e.stopPropagation();
    els[j]?.focus({ preventScroll: false });
  }
  const outside = (e) => box && !box.contains(e.target) && onclose?.();
</script>

<svelte:window onpointerdown={outside} />

<div class="ln" class:tv={TV}>
  <!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
  <div class="box" role="dialog" aria-modal="true" aria-labelledby="ln-h" tabindex="-1" bind:this={box} onkeydown={key}>
    <div class="hd">
      <h2 id="ln-h"><i aria-hidden="true"></i>{t('guide.liveNow')}</h2>
      <button type="button" class="x" onclick={() => onclose?.()} aria-label={t('sports.closeView')}>{TV ? t('sports.closeView') : '×'}</button>
    </div>
    {#if !SP.ok}<p class="note">{t('sports.noScores')}</p>{/if}
    {#if !list.length}
      <p class="note">{t('sports.empty')}</p>
    {:else}
      <div class="cards">
        {#each list as [k, e] (k)}
          {@const sc = scoreLine(e)}
          <button type="button" class="card" class:fin={e.st === 'post'} class:close={e.close && e.st === 'in'} onclick={() => onplay?.(e.cid)}>
            <span class="top">
              {#if e.lg}<span class="lg">{e.lg}</span>{/if}
              <span class="clk" class:on={e.st === 'in'}>{when(e)}</span>
            </span>
            <b class="m">{matchup(e)}</b>
            <span class="bot">
              {#if sc}<span class="sc">{sc}</span>{/if}
              <span class="ch">{chText(e)}</span>
            </span>
          </button>
        {/each}
      </div>
    {/if}
  </div>
</div>

<style>
  .ln {
    position: fixed;
    inset: 0;
    z-index: 80;
    display: flex;
    align-items: center;
    justify-content: center;
    background: rgba(0, 0, 0, 0.55);
  }
  .box {
    box-sizing: border-box;
    width: min(760px, calc(100vw - 24px));
    max-height: calc(100vh - 48px);
    overflow-y: auto;
    padding: 12px 14px 14px;
    border-radius: 14px;
    border: 1px solid var(--border);
    background: var(--panel, var(--surface));
    color: var(--text);
    outline: none;
  }
  .hd {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    margin-bottom: 8px;
  }
  h2 {
    margin: 0;
    font-size: 1rem;
    display: inline-flex;
    align-items: center;
    gap: 8px;
  }
  h2 i {
    width: 9px;
    height: 9px;
    border-radius: 50%;
    background: #e53935;
  }
  .note {
    margin: 4px 0 8px;
    color: var(--muted);
    font-size: 0.85rem;
  }
  .cards {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
    gap: 8px;
  }
  .card {
    display: flex;
    flex-direction: column;
    gap: 4px;
    min-width: 0;
    padding: 9px 11px;
    text-align: left;
    font: inherit;
    color: inherit;
    background: var(--surface);
    border: 1px solid var(--border);
    border-left: 4px solid var(--accent);
    border-radius: 10px;
    cursor: pointer;
    font-variant-numeric: tabular-nums;
  }
  .card:hover {
    background: var(--hover);
  }
  .card:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 1px;
  }
  .card.close {
    border-left-color: #e53935;
  }
  .card.fin {
    opacity: 0.6;
    border-left-color: var(--border);
  }
  .top,
  .bot {
    display: flex;
    align-items: center;
    gap: 8px;
    min-width: 0;
    font-size: 0.78rem;
  }
  .lg {
    flex: none;
    padding: 0 6px;
    border-radius: 4px;
    background: var(--hover, rgb(128 128 128 / 0.25));
    font-weight: 700;
    letter-spacing: 0.03em;
  }
  .clk {
    color: var(--muted);
    white-space: nowrap;
  }
  .clk.on {
    color: var(--text);
    font-weight: 600;
  }
  .m {
    font-weight: 600;
    font-size: 0.92rem;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .sc {
    flex: none;
    font-weight: 700;
    font-size: 0.95rem;
  }
  .ch {
    color: var(--muted);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .x {
    font: inherit;
    background: none;
    border: 0;
    color: var(--muted);
    font-size: 1.2rem;
    line-height: 1;
    padding: 4px 8px;
    border-radius: 8px;
    cursor: pointer;
  }
  /* TV (10 ft): one column, bigger text, solid focus ring (no soft effects) */
  .tv .box {
    width: min(720px, calc(100vw - 80px));
    max-height: calc(100vh - 80px);
  }
  .tv .cards {
    grid-template-columns: 1fr;
  }
  .tv .card {
    font-size: 1.05rem;
  }
  .tv .m {
    font-size: 1.1rem;
  }
  .tv .top,
  .tv .bot {
    font-size: 0.95rem;
  }
  .tv .card:focus,
  .tv .x:focus {
    outline: 3px solid var(--accent);
    outline-offset: 0;
    background: var(--hover);
  }
  .tv .x {
    font-size: 1rem;
    border: 2px solid var(--border);
  }
</style>
