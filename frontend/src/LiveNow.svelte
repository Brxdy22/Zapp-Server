<script>
  // dev140 "Live now" (lazy chunk, strings 'sports'): every game on now or starting within 30 min, from the
  // sports store (SP.ev, GET /api/sports/now; no fetch of its own). Opened by the guide pill (web + TV) and the
  // TV channel list's "Live now" group. Cards: league, Away @ Home, score, clock (pre: start time), channel.
  // OK / click = onplay(cid) (the guide's live play path; TV: full screen, native player). Esc / Back closes.
  // aria-modal: tvnav.js keeps the D-pad inside; arrows move between cards here (no per-frame work).
  import { onMount, tick } from 'svelte';
  import { t } from './i18n.svelte.js';
  import { SP, spOpen } from './spstate.svelte.js';
  import { liveList, matchup, scoreLine, cardKeys, mergeFeeds, feedTag, stage, leagueGroups } from './sports-core.js';
  import { time } from './time.js';
  import { TV } from './tv.js';

  let { onplay, onclose } = $props();
  let box = $state();
  const list = $derived(cardKeys(mergeFeeds(liveList(SP.ev))));
  const groups = $derived(leagueGroups(list));
  let pick = $state(null); // game with 2+ feeds: choose a version
  let pickAt = 0; // index of the game card that opened the picker (focus goes back to it)
  const go = (e, el) => {
    if (!(e.fs && e.fs.length > 1)) return onplay?.(e.cid);
    pickAt = Math.max(0, [...(box?.querySelectorAll('.cards .card') || [])].indexOf(el));
    pick = e;
  };
  // feed picker -> its game card (the old card is gone: a lost focus would let the next Back leave the app)
  function unpick() {
    pick = null;
    tick().then(() => (box?.querySelectorAll('.cards .card')[pickAt] || box?.querySelector('.card') || box)?.focus({ preventScroll: false }));
  }
  let sel = $state(''); // '' = all leagues
  const setSel = (v) => ((sel = v), (pick = null)); // any chip click closes the feed picker
  const shown = $derived(sel ? groups.filter((g) => g.id === sel) : groups);
  $effect(() => {
    if (sel && !groups.some((g) => g.id === sel)) setSel(''); // that league's games are gone
  });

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
  const feedText = (e, f) => `${matchup(e)} ${feedTag(f, e.fs)}`.trim();

  function key(e) {
    const d = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 }[e.key];
    if (!d) return;
    const els = [...box.querySelectorAll(pick ? '.pk button, .fl' : '.card, .x, .fl')];
    const i = els.indexOf(document.activeElement);
    const j = Math.max(0, Math.min(els.length - 1, i + d));
    e.preventDefault();
    e.stopPropagation();
    els[j]?.focus({ preventScroll: false });
  }
  const focusMe = (n, on = true) => on && n.focus({ preventScroll: true });
  // Back (TV remote: tvnav back() sends Escape to the focused element; Esc on the web): one level per press,
  // feed picker -> games -> closed. On the window (capture) so it works wherever the focus sits (body after a
  // re-render); never reaches the page under the dialog, so the APK never goes back in history or exits.
  function winKey(e) {
    if (e.key !== 'Escape' && e.key !== 'GoBack' && e.key !== 'BrowserBack') return;
    const a = document.activeElement;
    if (a && a !== document.body && box && !box.contains(a)) return; // a menu over it (hold-Back) closes first
    e.preventDefault();
    e.stopImmediatePropagation();
    if (pick) unpick();
    else onclose?.();
  }
  $effect(() => {
    addEventListener('keydown', winKey, true);
    return () => removeEventListener('keydown', winKey, true);
  });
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
    {#if groups.length > 1}
      <div class="fls" role="group" aria-label={t('sports.leagues')}>
        <button type="button" class="fl" class:on={!sel} aria-pressed={!sel} onclick={() => setSel('')}>{t('sports.all')} <b>{list.length}</b></button>
        {#each groups as g (g.id)}
          <button type="button" class="fl" class:on={sel === g.id} aria-pressed={sel === g.id} onclick={() => setSel(g.id)}>{g.lg} <b>{g.items.length}</b></button>
        {/each}
      </div>
    {/if}
    {#if pick}
      <div class="pk" role="group" aria-label={matchup(pick)}>
        <b class="m">{matchup(pick)}</b>
        {#each pick.fs as f, i (f.cid)}
          <button type="button" class="card s-{stage(pick)}" class:fin={pick.st === 'post'} use:focusMe={i === 0} onclick={() => onplay?.(f.cid)}>{feedText(pick, f)}</button>
        {/each}
        <button type="button" class="bk" onclick={unpick}>{t('title.back')}</button>
      </div>
    {:else}
    {#if !SP.ok}<p class="note">{t('sports.noScores')}</p>{/if}
    {#if !list.length}
      <p class="note">{t('sports.empty')}</p>
    {:else}
      {#each shown as g (g.id)}
      {#if groups.length > 1 && !sel}<h3 class="gh">{g.lg}</h3>{/if}
      <div class="cards">
        {#each g.items as [k, e] (k)}
          {@const sc = scoreLine(e)}
          <button type="button" class="card s-{stage(e)}" class:fin={e.st === 'post'} onclick={(ev) => go(e, ev.currentTarget)}>
            <span class="top">
              {#if e.lg}<span class="lg">{e.lg}</span>{/if}
              <span class="clk" class:on={e.st === 'in'}>{when(e)}</span>
            </span>
            <b class="m">{matchup(e)}</b>
            <span class="bot">
              {#if sc}<span class="sc">{sc}</span>{/if}
              <span class="ch">{e.fs && e.fs.length > 1 ? `${e.fs.length} feeds` : chText(e)}</span>
            </span>
          </button>
        {/each}
      </div>
      {/each}
    {/if}
    {/if}
  </div>
</div>

<style>
  .pk {
    display: flex;
    flex-direction: column;
    gap: 8px;
    padding: 8px;
  }
  .bk {
    align-self: flex-start;
    font: inherit;
    color: var(--muted);
    background: none;
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 4px 14px;
    cursor: pointer;
  }
  .tv .bk {
    font-size: 1rem;
    border-width: 2px;
  }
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
  /* stripe: white = just started, blue = about halfway, orange = late, red = late and close, grey = final */
  .card.s-pre {
    border-left-color: var(--border);
  }
  .card.s-white {
    border-left-color: #f5f5f5;
  }
  .card.s-blue {
    border-left-color: #2f80ed;
  }
  .card.s-orange {
    border-left-color: #fb8c00;
  }
  .card.s-red {
    border-left-color: #e53935;
  }
  .fls {
    display: flex;
    gap: 6px;
    overflow-x: auto;
    padding: 0 0 8px;
    scrollbar-width: none;
  }
  .fl {
    flex: none;
    font: inherit;
    font-size: 0.8rem;
    font-weight: 600;
    color: var(--muted);
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 999px;
    padding: 3px 10px;
    cursor: pointer;
  }
  .fl b {
    font-weight: 700;
    opacity: 0.7;
  }
  .fl.on {
    color: var(--text);
    border-color: var(--accent);
  }
  .fl:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 1px;
  }
  .gh {
    margin: 10px 0 6px;
    font-size: 0.78rem;
    letter-spacing: 0.06em;
    color: var(--muted);
  }
  .gh:first-of-type {
    margin-top: 2px;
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
  .tv .fl {
    font-size: 0.95rem;
  }
  .tv .fl:focus,
  .tv .card:focus,
  .tv .bk:focus,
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
