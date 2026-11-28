<script>
  // dev100 DVR S5: the Recordings page (#/recordings, lazy chunk, strings 'recs'). One GET /api/dvr/recordings
  // (server list cached 10 s, content ETag -> a re-read is a 304), three groups: In progress (progress bar), Recorded,
  // Scheduled; CAP cards each, then "More". Writes go through dvr.svelte.js (in-flight guard, one toast host) and
  // edit the page's own list at once (optimistic); the server list follows. Kid profiles: the server sends kid OK
  // rows only and refuses writes, so the page shows Play only (no toggles, no disk facts).
  import { onMount, tick } from 'svelte';
  import { t, tp, locale } from './i18n.svelte.js';
  import { kidOf } from './profiles.svelte.js';
  import { playRec, stopRec, cancelRec, deleteRec, extendRec, kidRec, isBusy } from './dvr.svelte.js';
  import { recPlayable } from './dvrcore.js';
  import { CAP, TICK_MS, group, progressOf, fmtSize, fmtMaker, applyEdit, canDelete, canCancel, canStop } from './reclist.js';

  const KID = !!kidOf();
  const STS = ['recording', 'completed', 'stopped', 'interrupted', 'failed', 'scheduled'];
  let items = $state(null); // null = first read on its way
  let free = $state(null);
  let err = $state('');
  let now = $state(Date.now());
  let cap = $state({ live: CAP, done: CAP, sched: CAP });
  let ask = $state(null); // the item a delete waits on (confirm dialog)
  let root;
  const g = $derived(group(items));
  const total = $derived(items ? items.length : 0);
  const when = $derived(fmtMaker(locale()));

  let seq = 0;
  async function load() {
    const my = ++seq;
    try {
      const r = await fetch('/api/dvr/recordings');
      const d = await r.json().catch(() => null);
      if (my !== seq) return;
      if (!r.ok || !Array.isArray(d?.items)) throw new Error(d?.error || `HTTP ${r.status}`);
      items = d.items;
      free = typeof d.free_gb === 'number' ? d.free_gb : null;
      err = '';
    } catch (e) {
      if (my === seq) err = e.message || 'error';
    }
  }

  onMount(() => {
    load().then(() => tick()).then(() => root?.setAttribute('data-ready', ''));
    // one timer, only while something records: bars move every 15 s, the list is re-read every 30 s
    let n = 0;
    const iv = setInterval(() => {
      if (document.hidden || !g.live.length) return;
      now = Date.now();
      if (++n % 2 === 0) load();
    }, TICK_MS);
    return () => clearInterval(iv);
  });

  // Optimistic write: the card changes now; a failed write (toast from dvr.svelte.js) re-reads the list.
  async function act(it, kind, fn, edit, arg) {
    if (isBusy({ id: it.id })) return;
    const before = items;
    items = applyEdit(items, it.id, edit, arg);
    const res = await fn();
    if (res === 'err') items = before;
    if (res !== 'busy') load();
  }
  const stop = (it) => act(it, 'stop', () => stopRec(it.id), 'stop');
  const cancel = (it) => act(it, 'cancel', () => cancelRec(it.id), 'gone');
  const extend = (it) => act(it, 'extend', () => extendRec(it.id, 30), 'extend', 30);
  const kid = (it) => act(it, 'kid', () => kidRec(it.id, !it.kid_ok), 'kid', !it.kid_ok);

  // Delete: confirm first (default focus Cancel, Esc / Back = Cancel, D-pad stays inside)
  let dlg = $state();
  let back = null;
  async function askDelete(it) {
    back = document.activeElement;
    ask = it;
    await tick();
    dlg?.querySelector('[data-k="cancel"]')?.focus({ preventScroll: true });
  }
  function closeAsk(yes) {
    const it = ask;
    ask = null;
    if (back?.isConnected) back.focus?.({ preventScroll: true });
    if (yes && it) act(it, 'delete', () => deleteRec(it.id), 'gone');
  }
  function dlgKey(e) {
    if (e.key === 'Escape' || e.key === 'GoBack' || e.key === 'BrowserBack') {
      e.preventDefault();
      e.stopPropagation();
      closeAsk(false);
    } else if (e.key.startsWith('Arrow')) {
      const bs = [...dlg.querySelectorAll('button')];
      const j = bs.indexOf(document.activeElement);
      e.preventDefault();
      e.stopPropagation();
      bs[(j + (e.key === 'ArrowLeft' || e.key === 'ArrowUp' ? bs.length - 1 : 1)) % bs.length]?.focus();
    }
  }

  const title = (it) => (it.sub ? `${it.title} · ${it.sub}` : it.title);
  const hide = (e) => (e.currentTarget.style.display = 'none');
  const more = (k) => (cap = { ...cap, [k]: cap[k] + CAP });
</script>

<div class="recs" bind:this={root}>
  <div class="vh">
    <h1>{t('recs.title')}</h1>
    {#if items}
      <p class="sum">{free != null && !KID ? tp('recs.head', total, { n: total, gb: free }) : tp('recs.headNoDisk', total, { n: total })}</p>
    {/if}
  </div>

  {#if err && !items}
    <div class="msg" role="alert">
      <p>{t('recs.loadFail', { error: err })}</p>
      <button type="button" onclick={load}>{t('recs.retry')}</button>
    </div>
  {:else if items && !total}
    <div class="empty">
      <p class="big">{KID ? t('recs.emptyKid') : t('recs.empty')}</p>
      {#if !KID}<p class="muted">{t('recs.emptyHint')}</p>{/if}
    </div>
  {:else if items}
    {#each [['live', g.live], ['done', g.done], ['sched', g.sched]] as [k, list] (k)}
      {#if list.length}
        <section aria-labelledby={`rh-${k}`}>
          <h2 id={`rh-${k}`}>{t('recs.' + k)} <span class="n">{list.length}</span></h2>
          <div class="grid" data-nav-list>
            {#each list.slice(0, cap[k]) as it (it.id)}
              {@render card(it)}
            {/each}
          </div>
          {#if list.length > cap[k]}
            <button type="button" class="more" onclick={() => more(k)}>{t('recs.more', { n: list.length - cap[k] })}</button>
          {/if}
        </section>
      {/if}
    {/each}
  {/if}
</div>

{#snippet card(it)}
  {@const w = when(it)}
  {@const can = recPlayable(it)}
  {@const busy = isBusy({ id: it.id })}
  <article class="card" class:busy>
    <button type="button" class="pic" tabindex="-1" disabled={!can} aria-label={t('recs.play') + ': ' + title(it)} onclick={() => playRec(it)}>
      <span class="ph" aria-hidden="true">{(it.title || '?').slice(0, 2)}</span>
      {#if it.poster}<img src={it.poster} alt="" loading="lazy" decoding="async" onerror={hide} />{/if}
      <span class="chip {it.status}">{#if it.status === 'recording'}<i aria-hidden="true"></i>{/if}{t('recs.st.' + (STS.includes(it.status) ? it.status : 'unknown'))}</span>
      {#if it.status === 'recording'}
        <span class="bar" aria-hidden="true"><span style:width={`${(progressOf(it, now) * 100).toFixed(1)}%`}></span></span>
      {/if}
    </button>
    <div class="txt">
      <h3 title={title(it)}>{it.title}</h3>
      {#if it.sub}<p class="sub">{it.sub}</p>{/if}
      <p class="meta">{w.day}{w.span ? ` · ${w.span}` : ''}{w.mins ? ` · ${t('recs.mins', { n: w.mins })}` : ''}{fmtSize(it.size) ? ` · ${fmtSize(it.size)}` : ''}{!can && canDelete(it) ? ` · ${t('recs.nofile')}` : ''}</p>
    </div>
    <div class="acts">
      {#if can}<button type="button" class="primary" onclick={() => playRec(it)}>{it.status === 'recording' ? t('recs.watchLive') : t('recs.play')}</button>{/if}
      {#if !KID}
        {#if canStop(it)}
          <button type="button" disabled={busy} onclick={() => extend(it)}>{t('recs.extend')}</button>
          <button type="button" class="warn" disabled={busy} onclick={() => stop(it)}>{t('recs.stop')}</button>
        {:else if canCancel(it)}
          <button type="button" class="warn" disabled={busy} onclick={() => cancel(it)}>{t('recs.cancel')}</button>
        {:else if canDelete(it)}
          <button type="button" class="warn" disabled={busy} onclick={() => askDelete(it)}>{t('recs.delete')}</button>
        {/if}
        <label class="kid" title={t('recs.kidAria', { title: it.title })}>
          <input type="checkbox" checked={it.kid_ok} disabled={busy} aria-label={t('recs.kidAria', { title: it.title })} onchange={() => kid(it)} />
          <span>{t('recs.kid')}</span>
        </label>
      {/if}
    </div>
  </article>
{/snippet}

{#if ask}
  <div class="back">
    <div class="dlg" role="alertdialog" aria-modal="true" aria-labelledby="rd-h" aria-describedby="rd-p" tabindex="-1" bind:this={dlg} onkeydown={dlgKey}>
      <h2 id="rd-h">{t('recs.delTitle')}</h2>
      <p id="rd-p">{t('recs.delText', { title: title(ask) })}</p>
      <div class="dacts">
        <button type="button" data-k="cancel" onclick={() => closeAsk(false)}>{t('common.cancel')}</button>
        <button type="button" data-k="delete" class="warn" onclick={() => closeAsk(true)}>{t('recs.delYes')}</button>
      </div>
    </div>
  </div>
{/if}

<style>
  /* own scroller like the other pages (main clips; phones scroll the document instead) */
  .recs {
    height: 100%;
    overflow-y: auto;
    overscroll-behavior: contain;
    box-sizing: border-box;
    padding: 20px 24px 40px;
    display: flex;
    flex-direction: column;
    gap: 22px;
    min-width: 0;
  }
  .vh {
    display: flex;
    align-items: baseline;
    flex-wrap: wrap;
    gap: 6px 16px;
  }
  h1 {
    margin: 0;
    font-size: 1.5rem;
  }
  .sum,
  .muted,
  .sub,
  .meta,
  .n {
    color: var(--muted);
  }
  .sum {
    margin: 0;
    font-size: 0.9rem;
  }
  h2 {
    margin: 0 0 10px;
    font-size: 1.1rem;
  }
  .n {
    font-weight: 400;
    font-size: 0.9rem;
  }
  .grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(240px, 1fr));
    gap: 14px;
  }
  .card {
    display: flex;
    flex-direction: column;
    min-width: 0;
    border: 1px solid var(--border);
    border-radius: var(--radius);
    background: var(--surface);
    overflow: hidden;
    contain: layout paint;
  }
  .card.busy {
    opacity: 0.7;
  }
  .pic {
    position: relative;
    display: block;
    width: 100%;
    aspect-ratio: 16 / 9;
    padding: 0;
    border: 0;
    background: var(--block);
    cursor: pointer;
    overflow: hidden;
  }
  .pic:disabled {
    cursor: default;
  }
  .pic img {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    object-fit: contain;
  }
  .ph {
    position: absolute;
    inset: 0;
    display: grid;
    place-items: center;
    font-size: 1.6rem;
    font-weight: 700;
    color: var(--muted);
    text-transform: uppercase;
  }
  .chip {
    position: absolute;
    left: 8px;
    top: 8px;
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 2px 8px;
    border-radius: 999px;
    font-size: 0.72rem;
    background: rgba(0, 0, 0, 0.62);
    color: #fff;
  }
  .chip.recording {
    background: #b3261e;
  }
  .chip.failed,
  .chip.interrupted {
    background: #7a4a00;
  }
  .chip i {
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: #fff;
    animation: blink 1.6s ease-in-out infinite;
  }
  @keyframes blink {
    50% {
      opacity: 0.25;
    }
  }
  .bar {
    position: absolute;
    left: 0;
    right: 0;
    bottom: 0;
    height: 4px;
    background: rgba(0, 0, 0, 0.45);
  }
  .bar > span {
    display: block;
    height: 100%;
    background: #e5483b;
  }
  .txt {
    padding: 10px 12px 0;
    min-width: 0;
  }
  h3 {
    margin: 0;
    font-size: 0.98rem;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .sub,
  .meta {
    margin: 3px 0 0;
    font-size: 0.82rem;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .acts {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px;
    padding: 10px 12px 12px;
    margin-top: auto;
  }
  button {
    padding: 5px 12px;
    font: inherit;
    font-size: 0.85rem;
    color: var(--text);
    background: var(--hover);
    border: 1px solid var(--border);
    border-radius: 999px;
    cursor: pointer;
  }
  button:hover:not(:disabled) {
    background: var(--block-hover);
  }
  button:disabled {
    opacity: 0.55;
    cursor: default;
  }
  button.primary {
    background: var(--accent);
    color: var(--on-accent);
    border-color: transparent;
  }
  button.warn {
    border-color: #c0392b;
  }
  .kid {
    margin-left: auto;
    display: inline-flex;
    align-items: center;
    gap: 4px;
    font-size: 0.82rem;
    color: var(--muted);
    cursor: pointer;
  }
  .kid input {
    margin: 0;
    accent-color: var(--accent);
  }
  .more {
    margin-top: 12px;
  }
  .empty .big {
    font-size: 1.1rem;
    margin: 0 0 6px;
  }
  .empty p,
  .msg p {
    margin: 0 0 8px;
  }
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
  .dlg h2 {
    margin: 0;
  }
  .dlg p {
    margin: 0;
  }
  .dacts {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    margin-top: 4px;
  }
  @media (prefers-reduced-motion: reduce) {
    .chip i {
      animation: none;
    }
  }
  @media (max-width: 700px) {
    .recs {
      height: auto;
      overflow: visible;
      padding: 12px 4px 24px;
    }
    .grid {
      grid-template-columns: repeat(auto-fill, minmax(160px, 1fr));
      gap: 10px;
    }
  }
</style>
