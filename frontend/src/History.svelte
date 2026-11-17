<script>
  // My Zapp > History (#/myzapp/history, own lazy chunk): movies and episodes this profile watched, newest
  // first, grouped by day, 50 per page (GET /api/history?page=). Zapp plays + AerioTV progress, merged per
  // movie / episode on the server (history.py). Row: opens the title (episodes: their series); buttons Mark
  // watched / unwatched (POST /api/vod/watched) and Remove (POST /api/history/remove: hidden in Zapp only,
  // back once played again). Hold OK / right-click: the same as a menu (titleacts.js openHistory).
  // Clear history asks inside the page (no confirm() on the TV WebView). TV: the rows are the page's
  // [data-nav-list] (first entry), Right reaches the buttons, Back leaves (tvnav). One read per page shown,
  // again after a change; nothing polls.
  import { untrack } from 'svelte';
  import { t, lazy } from './i18n.svelte.js';
  import { CW, markWatched } from './watch.svelte.js';
  import { time } from './time.js';
  import { groupDays, rowHref, shareOf, rowKey, dropRow, focusAfter } from './history.js';

  let pg = $state(0);
  let d = $state.raw(null);
  let err = $state(false);
  let asking = $state(false);
  let listEl = $state();
  let ctl = null;

  async function load(p = pg) {
    ctl?.abort();
    const c = (ctl = new AbortController());
    try {
      const r = await fetch(`/api/history?page=${p}`, { signal: c.signal });
      if (!r.ok) throw new Error(String(r.status));
      const j = await r.json();
      if (c !== ctl) return;
      d = j;
      pg = j.page;
      err = false;
    } catch (e) {
      if (e.name !== 'AbortError' && c === ctl) err = true;
    }
  }
  // first read, and again when a watched mark changed anywhere (CW bumps; cheap server memo)
  $effect(() => {
    CW.n;
    untrack(() => load());
    return () => ctl?.abort();
  });

  const groups = $derived(d ? groupDays(d.rows, d.now) : []);
  const fmtDay = new Intl.DateTimeFormat([], { weekday: 'long', day: 'numeric', month: 'long' });
  const dayLabel = (g) => (g.rel === 0 ? t('hist.today') : g.rel === 1 ? t('hist.yesterday') : fmtDay.format(new Date(g.at * 1000)));
  const label = (r) => r.name || (r.kind === 'movie' ? t('mine.movie') : r.sub || '');

  const post = (url, body) => fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });

  // focus the row that takes the removed one's place (TV: the D-pad stays in the list)
  function refocus(i, n) {
    const j = focusAfter(n, i);
    queueMicrotask(() => {
      const el = j >= 0 ? listEl?.querySelectorAll('a.main')[j] : listEl?.closest('.my')?.querySelector('.hh a, .hh button');
      if (el) (window.zappTV?.focus || ((x) => x.focus({ preventScroll: true })))(el);
    });
  }
  function remove(r) {
    const all = [...(listEl?.querySelectorAll('a.main') || [])];
    const i = all.findIndex((a) => a.dataset.k === rowKey(r));
    const hadFocus = listEl?.contains(document.activeElement);
    d = dropRow(d, r.kind, r.id);
    if (hadFocus) refocus(i, all.length);
    post('/api/history/remove', { items: [{ kind: r.kind, id: r.id }] })
      .catch(() => {})
      .finally(() => CW.n++); // reload: the server clamps the page when its last row went
  }
  function mark(r, watched) {
    d = { ...d, rows: d.rows.map((x) => (x === r ? { ...x, f: watched ? 1 : 0 } : x)) };
    markWatched([{ kind: r.kind, id: r.id, sid: r.sid ?? null }], watched);
  }
  async function clearAll() {
    asking = false;
    d = d && { ...d, rows: [], total: 0, pages: 1, page: 0 };
    pg = 0;
    try {
      await post('/api/history/clear', { all: true });
    } catch {}
    CW.n++;
  }
  function menu(e, r) {
    e.preventDefault();
    e.stopPropagation(); // App's title menu (tvhold is not cancelable: only stopping it keeps that one shut)
    const el = e.currentTarget;
    lazy(import('./titleacts.js'), 'watch', 'title').then((A) =>
      A.openHistory(el, r, { mark: (w) => mark(r, w), remove: () => remove(r) }),
    );
  }
  function go(p) {
    load(p);
    listEl?.closest('.my')?.scrollTo?.(0, 0);
  }
  const askKey = (e) => e.key === 'Escape' && asking && (e.preventDefault(), (asking = false));
</script>

<div class="hh">
  <p class="hint">{t('hist.hint')}</p>
  {#if d?.total}
    {#if asking}
      <!-- svelte-ignore a11y_no_noninteractive_element_interactions (Back / Esc cancels the in-page confirm) -->
      <div class="ask" role="group" onkeydown={askKey}>
        <span>{t('hist.clearAsk')}</span>
        <button class="danger" onclick={clearAll}>{t('hist.clearYes')}</button>
        <button onclick={() => (asking = false)}>{t('common.cancel')}</button>
      </div>
    {:else}
      <button class="clr" onclick={() => (asking = true)}>{t('hist.clear')}</button>
    {/if}
  {/if}
</div>

{#if err && !d}
  <p class="muted">{t('hist.err')} <button class="lnk" onclick={() => load()}>{t('hist.retry')}</button></p>
{:else if d && !d.rows.length}
  <p class="muted">{t('hist.empty')}</p>
{:else if d}
  <div class="list" bind:this={listEl} data-nav-list>
    {#each groups as g (g.key)}
      <h2 data-nav-skip>{dayLabel(g)}</h2>
      {#each g.rows as r (rowKey(r))}
        {@const s = shareOf(r.f)}
        <div class="row">
          <a class="main" href={rowHref(r)} data-k={rowKey(r)} data-hold ontvhold={(e) => menu(e, r)} oncontextmenu={(e) => !e.shiftKey && menu(e, r)}>
            <span class="art">
              {#if r.poster}<img src={r.poster} alt="" loading="lazy" decoding="async" />{/if}
            </span>
            <span class="txt">
              <b>{label(r)}</b>
              {#if r.kind === 'episode' && r.sub}<span class="sub">{r.sub}</span>{/if}
              <span class="meta">
                {time(r.at * 1000)} · {s.done ? t('hist.watched') : t('hist.pct', { n: s.pct })}
              </span>
              <span class="bar" aria-hidden="true"><i style:width={`${s.pct}%`}></i></span>
            </span>
          </a>
          {#if s.pct > 0}
            <button class="act" onclick={() => mark(r, false)} aria-label={t('hist.unwatchAria', { name: label(r) })}>{t('hist.unwatch')}</button>
          {:else}
            <button class="act" onclick={() => mark(r, true)} aria-label={t('hist.watchAria', { name: label(r) })}>{t('hist.watch')}</button>
          {/if}
          <button class="act" onclick={() => remove(r)} aria-label={t('hist.removeAria', { name: label(r) })}>{t('hist.remove')}</button>
        </div>
      {/each}
    {/each}
  </div>
  {#if d.pages > 1}
    <div class="pager">
      <button disabled={pg <= 0} onclick={() => go(pg - 1)}>{t('hist.newer')}</button>
      <span>{t('hist.page', { n: pg + 1, m: d.pages })}</span>
      <button disabled={pg >= d.pages - 1} onclick={() => go(pg + 1)}>{t('hist.older')}</button>
    </div>
  {/if}
{/if}

<style>
  .hh {
    display: flex;
    align-items: center;
    gap: 12px;
    flex-wrap: wrap;
  }
  .hint,
  .muted {
    margin: 0;
    color: var(--muted);
    font-size: 13px;
    line-height: 1.45;
    flex: 1 1 280px;
  }
  .ask {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
    font-size: 13px;
  }
  button {
    font: inherit;
    font-size: 13px;
    font-weight: 600;
    cursor: pointer;
    border-radius: 999px;
    border: 1px solid var(--border);
    background: var(--surface);
    color: var(--text);
    padding: 6px 14px;
  }
  button:hover,
  button:focus-visible {
    border-color: var(--accent);
  }
  button:disabled {
    opacity: 0.4;
    cursor: default;
  }
  .danger {
    background: #c0392b;
    border-color: #c0392b;
    color: #fff;
  }
  .lnk {
    border: 0;
    background: none;
    color: var(--accent);
    padding: 0;
  }
  .list {
    display: flex;
    flex-direction: column;
    gap: 6px;
    max-width: 900px;
  }
  h2 {
    margin: 14px 0 4px;
    font-size: 14px;
    font-weight: 700;
    color: var(--muted);
    text-transform: capitalize;
  }
  h2:first-child {
    margin-top: 0;
  }
  .row {
    display: flex;
    align-items: center;
    gap: 8px;
    border-radius: 10px;
    padding: 4px 8px 4px 4px;
    background: var(--surface);
  }
  .main {
    flex: 1;
    min-width: 0;
    display: flex;
    align-items: center;
    gap: 12px;
    color: inherit;
    text-decoration: none;
    border-radius: 8px;
    padding: 2px;
  }
  .main:hover b,
  .main:focus-visible b {
    color: var(--accent);
  }
  .main:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 2px;
  }
  .art {
    flex: none;
    width: 44px;
    aspect-ratio: 2 / 3;
    border-radius: 6px;
    overflow: hidden;
    background: var(--hover);
  }
  .art img {
    width: 100%;
    height: 100%;
    object-fit: cover;
    display: block;
  }
  .txt {
    min-width: 0;
    display: flex;
    flex-direction: column;
    gap: 2px;
  }
  b,
  .sub {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  b {
    font-size: 14px;
  }
  .sub,
  .meta {
    font-size: 12.5px;
    color: var(--muted);
  }
  .meta {
    font-variant-numeric: tabular-nums;
  }
  .bar {
    display: block;
    width: 120px;
    max-width: 100%;
    height: 3px;
    border-radius: 2px;
    background: var(--border);
    overflow: hidden;
  }
  .bar i {
    display: block;
    height: 100%;
    background: var(--accent);
  }
  .act {
    flex: none;
    padding: 5px 12px;
  }
  .pager {
    display: flex;
    align-items: center;
    gap: 12px;
    font-size: 13px;
    color: var(--muted);
  }
  @media (max-width: 600px) {
    .row {
      flex-wrap: wrap;
    }
    .main {
      flex-basis: 100%;
    }
    .act {
      margin-left: 56px;
    }
    .act + .act {
      margin-left: 0;
    }
  }
</style>
