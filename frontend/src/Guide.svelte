<script module>
  // Track grid viewport height without a resize loop per render
  function observe(node) {
    const ro = new ResizeObserver(() => node.dispatchEvent(new Event('scroll')));
    ro.observe(node);
    return { destroy: () => ro.disconnect() };
  }
</script>

<script>
  import { untrack } from 'svelte';
  import {
    P, T, play, dockTarget, setDockH, dockLimits, setLayout, savedTiles, resumeOthers, MAX_TILES,
  } from './player.svelte.js';
  import { D, loadData, inGroup, FAV } from './data.svelte.js';
  import Star from './Star.svelte';
  import { time, range } from './time.js';
  import Splitter from './Splitter.svelte';
  const guideDef = () => innerHeight * 0.32;
  const dockH = $derived(P.dockH ?? guideDef());

  let { channelId = null } = $props();

  const PX = 4; // px per minute; 30 min = 120 px
  const MIN = 60000;
  const ROW_H = 52;
  const HEAD_H = 32;
  const BUF = 6;
  const CH_W = typeof innerWidth !== 'undefined' && innerWidth < 700 ? 128 : 220;

  let guide = $state(null);
  let gerr = $state('');
  let group = $state(null);
  let now = $state(Date.now());
  let sel = $state({ r: 0, p: 0 });
  let gridEl = $state();
  let scrollTop = $state(0);
  let viewH = $state(600);
  let scrolledToNow = false;

  $effect(() => {
    loadData();
    fetch('/api/guide?hours=12')
      .then((r) => (r.ok ? r.json() : Promise.reject(r.status)))
      .then((g) => (guide = g))
      .catch(() => (gerr = 'Could not load guide.'));
    const t = setInterval(() => (now = Date.now()), 30000);
    return () => clearInterval(t);
  });

  // Window aligned to 30-min slots
  const win = $derived.by(() => {
    if (!guide) return null;
    const s = Math.floor(Date.parse(guide.start) / (30 * MIN)) * 30 * MIN;
    const e = Math.ceil(Date.parse(guide.end) / (30 * MIN)) * 30 * MIN;
    return { s, e, w: ((e - s) / MIN) * PX };
  });
  const slots = $derived(win ? Array.from({ length: (win.e - win.s) / (30 * MIN) }, (_, i) => win.s + i * 30 * MIN) : []);

  // Parse programs once per load
  const parsed = $derived.by(() => {
    const out = {};
    if (!guide || !win) return out;
    for (const [cid, progs] of Object.entries(guide.channels)) {
      out[cid] = progs.map((p) => {
        const s = Date.parse(p.start);
        const e = Date.parse(p.end);
        const a = Math.max(s, win.s);
        const b = Math.min(e, win.e);
        return { ...p, s, e, x: ((a - win.s) / MIN) * PX, w: ((b - a) / MIN) * PX, clip: s < win.s };
      });
    }
    return out;
  });

  // Search by channel name or number
  let query = $state('');
  let searchEl;
  const q = $derived(query.trim().toLowerCase());
  const match = (c, t) => !t || c.name.toLowerCase().includes(t) || String(c.number ?? '').startsWith(t);
  $effect(() => {
    const on = (e) => {
      const t = e.target;
      if (e.key !== '/' || e.ctrlKey || e.metaKey || e.altKey) return;
      if (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName)) return;
      e.preventDefault();
      searchEl?.focus();
    };
    addEventListener('keydown', on);
    return () => removeEventListener('keydown', on);
  });
  function searchKey(e) {
    if (e.key === 'ArrowDown' || e.key === 'Enter') {
      e.preventDefault();
      sel = { r: 0, p: -1 };
      pin = rows[0]?.ch.id ?? null;
      gridEl?.focus();
      if (gridEl) gridEl.scrollTop = 0;
    } else if (e.key === 'Escape') {
      query = '';
    }
  }

  const rows = $derived(
    D.channels
      .filter((c) => inGroup(c, group) && match(c, q))
      .map((ch) => {
        const progs = parsed[ch.id];
        return {
          ch,
          progs: progs?.length
            ? progs
            : win
              ? [{ title: 'No guide data', none: true, s: win.s, e: win.e, x: 0, w: win.w, description: '' }]
              : [],
        };
      })
  );

  const first = $derived(Math.max(0, Math.floor((scrollTop - HEAD_H) / ROW_H) - BUF));
  const last = $derived(Math.min(rows.length, Math.ceil((scrollTop + viewH) / ROW_H) + BUF));
  const visible = $derived(rows.slice(first, last).map((row, k) => ({ ...row, i: first + k })));

  const nowX = $derived(win ? ((now - win.s) / MIN) * PX : 0);
  // Details: a selected program, or what is airing now on a pinned channel
  let pin = $state(null);

  // Wide mode: full-width player, details in a bar under it (persisted)
  let wide = $state(readWide());
  let previewEl = $state();
  function readWide() {
    try {
      return localStorage.getItem('zapp.guideWide') === '1';
    } catch {
      return false;
    }
  }
  function setWide(v) {
    wide = v;
    try {
      localStorage.setItem('zapp.guideWide', v ? '1' : '0');
    } catch {}
  }
  // Double-click a channel cell: player to max height (same path as dragging
  // the bar fully down); again restores the previous height.
  let prevH; // undefined = nothing to restore
  function maxToggle(row) {
    playRow(row);
    const max = dockLimits().max;
    if (prevH !== undefined && P.dockH === max) {
      setDockH(prevH);
      prevH = undefined;
    } else {
      prevH = P.dockH;
      setDockH(max);
    }
    snap(P.dockH);
  }

  // Resize bar snap: wide once the 16:9 player would pass 60% of the row
  function snap(h) {
    if (h == null) return setWide(false);
    const w = previewEl?.clientWidth || innerWidth;
    const want = ((P.layout === 2 ? 2 : 1) * h * 16) / 9 > 0.6 * w;
    if (want !== wide) setWide(want);
  }
  const detail = $derived.by(() => {
    if (pin != null) {
      const ch = D.channels.find((c) => c.id === pin);
      if (!ch) return null;
      const progs = parsed[ch.id] || [];
      const prog = progs.find((p) => p.s <= now && p.e > now) || {
        title: progs.length ? 'Nothing airing now' : 'No guide data',
        none: true,
        description: '',
      };
      return { ch, prog };
    }
    const row = rows[sel.r];
    return row && row.progs[sel.p] ? { ch: row.ch, prog: row.progs[sel.p] } : null;
  });

  // A channel started some other way (Live, hash link): show what it airs now
  $effect(() => {
    const id = P.ch?.id;
    if (id == null) return;
    untrack(() => {
      pin = id;
      const r = rows.findIndex((x) => x.ch.id === id);
      if (r >= 0) sel = { r, p: -1 };
    });
  });

  // Keep selection valid and default it to the program airing now
  $effect(() => {
    if (!rows.length) return;
    if (sel.r >= rows.length) sel = { r: rows.length - 1, p: 0 };
    else if (sel.p >= 0 && !rows[sel.r].progs[sel.p]) sel = { r: sel.r, p: nowIndex(rows[sel.r].progs, now) };
  });

  $effect(() => {
    if (gridEl && win && !scrolledToNow) {
      scrolledToNow = true;
      gridEl.scrollLeft = Math.max(0, nowX - 120);
      const r = rows[sel.r];
      if (r) sel = { r: sel.r, p: nowIndex(r.progs, now) };
    }
  });

  function nowIndex(progs, t) {
    const i = progs.findIndex((p) => p.s <= t && p.e > t);
    return i < 0 ? 0 : i;
  }

  function measure() {
    scrollTop = gridEl.scrollTop;
    viewH = gridEl.clientHeight;
  }

  function playRow(r) {
    if (!r) return;
    const h = `#/live/${r.ch.id}`;
    if (location.hash === h) {
      P.handled = r.ch.id;
      if (P.ch?.id !== r.ch.id) play(r.ch);
    } else location.hash = h;
  }

  // Multiview: restore other tiles' channels once channels load
  let restored = false;
  $effect(() => {
    if (restored || !D.loaded) return;
    restored = true;
    untrack(() => {
      const byId = (id) => D.channels.find((c) => c.id === id);
      for (let i = 0; i < P.layout; i++) {
        const ch = byId(savedTiles.ids?.[i]);
        if (i !== P.active && ch && !T[i].ch) T[i].ch = ch;
      }
      if (channelId == null && !P.ch) {
        const ch = byId(savedTiles.ids?.[P.active]);
        if (ch) location.hash = `#/live/${ch.id}`;
      }
      if (P.dockEl && !P.floating) resumeOthers();
    });
  });
  const LAYOUTS = [1, 2, 4].filter((n) => n <= MAX_TILES);
  const distinct = $derived(new Set(T.slice(0, P.layout).map((t) => t.ch?.id).filter((x) => x != null)).size);
  const dockW = $derived(((P.layout === 2 ? 2 : 1) * dockH * 16) / 9);

  // Route -> playback in the preview dock
  $effect(() => {
    const id = channelId;
    const ch = D.channels.find((c) => c.id === id);
    if (ch && id !== P.handled) {
      P.handled = id;
      if (P.ch?.id !== id) play(ch);
    }
  });

  function reveal() {
    const p = rows[sel.r]?.progs[sel.p];
    if (!gridEl) return;
    const top = HEAD_H + sel.r * ROW_H;
    if (top - HEAD_H < gridEl.scrollTop) gridEl.scrollTop = top - HEAD_H;
    else if (top + ROW_H > gridEl.scrollTop + gridEl.clientHeight) gridEl.scrollTop = top + ROW_H - gridEl.clientHeight;
    if (!p) return;
    const vw = gridEl.clientWidth - CH_W;
    if (p.x < gridEl.scrollLeft) gridEl.scrollLeft = p.x;
    else if (p.x + Math.min(p.w, vw) > gridEl.scrollLeft + vw) gridEl.scrollLeft = p.x + Math.min(p.w, vw) - vw;
  }

  function onKey(e) {
    const row = rows[sel.r];
    if (!row) return;
    let { r, p } = sel;
    if (e.key === 'ArrowRight') p = Math.min(row.progs.length - 1, p + 1);
    else if (e.key === 'ArrowLeft') p = Math.max(-1, p - 1);
    else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      const t = Math.max(row.progs[p]?.s ?? now, win.s);
      r = Math.min(rows.length - 1, Math.max(0, r + (e.key === 'ArrowDown' ? 1 : -1)));
      p = p < 0 ? -1 : nowIndex(rows[r].progs, t);
    } else if (e.key === 'Enter') {
      e.preventDefault();
      return playRow(row);
    } else return;
    e.preventDefault();
    sel = { r, p };
    pin = p < 0 ? rows[r].ch.id : null;
    reveal();
  }

  const hide = (e) => (e.currentTarget.style.visibility = 'hidden');
</script>

<div class="guide">
  <div class="preview" class:wide bind:this={previewEl} style="--dock-h:{dockH}px;--dock-w:{dockW}px">
    <div class="dock" use:dockTarget></div>
    {#if P.floating && P.ch}
      <div class="ph">
        <span>Playing in mini player</span>
        <button class="play" onclick={() => (P.floating = false)}>Dock player</button>
      </div>
    {/if}
    <details class="info" open>
      <summary>{detail ? detail.prog.title : 'Details'}</summary>
      {#if detail}
        <p class="meta">
          {#if !detail.prog.none}{range(detail.prog.s, detail.prog.e)} · {/if}{detail.ch.number ?? ''}
          {detail.ch.name}
        </p>
        {#if detail.prog.description}<p class="desc">{detail.prog.description}</p>{/if}
        <button class="play" onclick={() => playRow({ ch: detail.ch })}>
          {P.ch?.id === detail.ch.id ? 'Watching' : 'Watch'}
        </button>
      {:else}
        <p class="meta">Select a program.</p>
      {/if}
    </details>
  </div>
  <div class="barrow">
    <Splitter def={guideDef} onchange={snap} />
    {#if LAYOUTS.length > 1}
      <div class="layouts" role="group" aria-label="Multiview layout">
        {#each LAYOUTS as n (n)}
          <button class="mode" class:on={P.layout === n} aria-pressed={P.layout === n} onclick={() => setLayout(n)}>{n}</button>
        {/each}
      </div>
    {/if}
    <button class="mode" onclick={() => setWide(!wide)} aria-pressed={wide}>{wide ? 'Normal' : 'Wide'}</button>
  </div>

  {#if distinct >= 3}
    <p class="hint">Each different channel uses one provider connection.</p>
  {/if}
  <div class="filters">
  <input
    class="search"
    type="search"
    placeholder="Search  ( / )"
    aria-label="Search channels by name or number"
    bind:value={query}
    bind:this={searchEl}
    onkeydown={searchKey}
  />
  <div class="chips">
    <button class="chip" class:on={group === FAV} onclick={() => (group = FAV)}>Favourites</button>
    {#each D.groups as g (g.id)}
      <button class="chip" class:on={group === g.id} onclick={() => (group = g.id)}>{g.name}</button>
    {/each}
    <button class="chip" class:on={group === null} onclick={() => (group = null)}>All</button>
  </div>
  </div>

  {#if gerr || D.error}<p class="meta">{gerr || D.error}</p>{/if}

  <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
  <div
    class="grid"
    bind:this={gridEl}
    onscroll={measure}
    onkeydown={onKey}
    tabindex="0"
    role="grid"
    aria-label="Guide"
    use:observe
  >
    {#if win}
      <div class="inner" style="width:{CH_W + win.w}px;height:{HEAD_H + rows.length * ROW_H}px">
        <div class="head" style="width:{CH_W + win.w}px">
          <div class="corner" style="width:{CH_W}px"></div>
          {#each slots as t, i (t)}
            <div class="slot" style="left:{CH_W + i * 30 * PX}px">{time(t)}</div>
          {/each}
          {#if nowX > 0 && nowX < win.w}
            <div class="nowtag" style="left:{CH_W + nowX}px">{time(now)}</div>
          {/if}
        </div>
        {#each visible as row (row.ch.id)}
          <div class="row" style="top:{HEAD_H + row.i * ROW_H}px;width:{CH_W + win.w}px">
            <div class="chan" style="width:{CH_W}px" class:playing={P.ch?.id === row.ch.id}>
              <button
                class="chanbtn"
                ondblclick={() => maxToggle(row)}
                class:sel={sel.r === row.i && sel.p === -1}
                tabindex="-1"
                onclick={() => {
                  sel = { r: row.i, p: -1 };
                  pin = row.ch.id;
                  playRow(row);
                }}
              >
                <span class="logo"
                  >{#if row.ch.logo_id}<img src={`/api/logo/${row.ch.logo_id}`} alt="" loading="lazy" onerror={hide} />{/if}</span
                >
                <span class="num">{row.ch.number ?? ''}</span>
                <span class="name">{row.ch.name}</span>
              </button>
              <Star id={row.ch.id} />
            </div>
            {#each row.progs as p, j}
              <button
                class="prog"
                class:none={p.none}
                class:clip={p.clip}
                class:air={p.s <= now && p.e > now}
                class:playing={P.ch?.id === row.ch.id && p.s <= now && p.e > now}
                class:sel={sel.r === row.i && sel.p === j}
                style="left:{CH_W + p.x}px;width:{p.w}px"
                tabindex="-1"
                onclick={() => {
                  sel = { r: row.i, p: j };
                  pin = null;
                }}
                ondblclick={() => playRow(row)}
                ><b>{p.title}</b>{#if !p.none}<small>{range(p.s, p.e)}</small>{/if}</button
              >
            {/each}
          </div>
        {/each}
        <div class="now" style="left:{CH_W + nowX}px"></div>
      </div>
    {:else if !gerr}
      <p class="meta pad">Loading guide...</p>
    {/if}
  </div>
</div>


<style>
  .guide {
    display: flex;
    flex-direction: column;
    gap: 12px;
    height: 100%;
    min-height: 0;
  }
  .barrow {
    flex: none;
    display: flex;
    align-items: center;
    gap: 8px;
  }
  .barrow :global(.split) {
    flex: 1;
  }
  .mode {
    flex: none;
    padding: 2px 10px;
    font: inherit;
    font-size: 0.75rem;
    color: var(--muted);
    background: none;
    border: 1px solid var(--border);
    border-radius: 999px;
    cursor: pointer;
  }
  .layouts {
    display: flex;
    gap: 4px;
  }
  .mode.on,
  .mode.on:hover {
    color: var(--on-accent);
    background: var(--accent);
    border-color: var(--accent);
  }
  .hint {
    flex: none;
    margin: -4px 0 0;
    font-size: 0.8rem;
    color: var(--muted);
  }
  .mode:hover {
    color: var(--text);
    background: var(--hover);
  }
  .preview.wide {
    flex-direction: column;
  }
  .preview.wide .dock,
  .preview.wide .ph {
    width: 100%;
  }
  .preview.wide .info {
    height: auto;
    max-height: 18vh;
  }
  .preview {
    flex: none;
    display: flex;
    gap: 12px;
    min-width: 0;
  }
  .dock {
    flex: none;
    width: min(60%, var(--dock-w));
  }
  .dock:empty {
    display: none;
  }
  .ph {
    flex: none;
    width: min(60%, var(--dock-w));
    height: var(--dock-h);
    box-sizing: border-box;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 8px;
    color: var(--muted);
    border: 1px dashed var(--border);
    border-radius: var(--radius);
  }
  .info {
    flex: 1;
    min-width: 0;
    height: var(--dock-h);
    box-sizing: border-box;
    overflow-y: auto;
    padding: 12px 16px;
    background: var(--surface);
    border-radius: var(--radius);
  }
  summary {
    font-weight: 600;
    font-size: 1.1rem;
    cursor: pointer;
  }
  .meta {
    color: var(--muted);
    margin: 6px 0;
  }
  .pad {
    padding: 12px;
  }
  .desc {
    margin: 8px 0;
    line-height: 1.45;
  }
  .play {
    margin-top: 4px;
    padding: 7px 18px;
    font: inherit;
    font-weight: 600;
    color: var(--on-accent);
    background: var(--accent);
    border: 0;
    border-radius: 999px;
    cursor: pointer;
  }
  .filters {
    flex: none;
    display: flex;
    align-items: center;
    gap: 8px;
    min-width: 0;
  }
  .search {
    flex: none;
    width: 220px;
    box-sizing: border-box;
    padding: 6px 12px;
    font: inherit;
    color: var(--text);
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 999px;
  }
  .chips {
    flex: 1;
    min-width: 0;
    display: flex;
    gap: 6px;
    overflow-x: auto;
    padding-bottom: 2px;
  }
  .chip {
    flex: none;
    padding: 5px 12px;
    font: inherit;
    font-size: 0.85rem;
    color: var(--text);
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 999px;
    cursor: pointer;
  }
  .chip:hover {
    background: var(--hover);
  }
  .chip.on {
    background: var(--accent);
    border-color: var(--accent);
    color: var(--on-accent);
  }
  .grid {
    flex: 1;
    min-height: 200px;
    overflow: auto;
    background: var(--surface);
    border-radius: var(--radius);
    overscroll-behavior: contain;
  }
  .inner {
    position: relative;
  }
  .head {
    position: sticky;
    top: 0;
    z-index: 3;
    height: 32px;
    background: var(--panel);
    border-bottom: 1px solid var(--border);
  }
  .corner {
    position: sticky;
    left: 0;
    height: 100%;
    background: var(--panel);
    z-index: 1;
  }
  .nowtag {
    position: absolute;
    top: 6px;
    transform: translateX(-50%);
    padding: 1px 6px;
    font-size: 0.7rem;
    font-weight: 600;
    line-height: 18px;
    white-space: nowrap;
    color: var(--on-accent);
    background: var(--accent);
    border-radius: 999px;
    z-index: 1;
    font-variant-numeric: tabular-nums;
  }
  .slot {
    position: absolute;
    top: 0;
    line-height: 32px;
    padding-left: 6px;
    font-size: 0.8rem;
    white-space: nowrap;
    font-variant-numeric: tabular-nums;
    color: var(--muted);
    border-left: 1px solid var(--border);
  }
  .row {
    position: absolute;
    left: 0;
    height: 52px;
    box-shadow: inset 0 -1px 0 var(--divider);
  }
  .chan {
    position: sticky;
    left: 0;
    z-index: 2;
    box-sizing: border-box;
    height: 100%;
    display: flex;
    align-items: center;
    gap: 8px;
    gap: 2px;
    padding: 0 2px 0 4px;
    background: var(--panel);
    border-right: 1px solid var(--border);
    border-bottom: 1px solid var(--divider);
  }
  .chanbtn {
    flex: 1;
    min-width: 0;
    height: 46px;
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 0 6px;
    font: inherit;
    color: inherit;
    text-align: left;
    background: var(--block);
    border: 1px solid transparent;
    border-radius: 6px;
    cursor: pointer;
  }
  .chanbtn:hover {
    background: var(--block-hover);
  }
  .chan.playing .chanbtn {
    background: var(--accent-soft);
    border-color: var(--accent);
  }
  .chanbtn.sel {
    outline: 2px solid var(--accent);
    outline-offset: -2px;
  }
  .logo {
    flex: none;
    width: 34px;
    height: 24px;
    display: grid;
    place-items: center;
  }
  .logo img {
    max-width: 100%;
    max-height: 100%;
    object-fit: contain;
  }
  .num {
    flex: none;
    color: var(--accent);
    font-size: 0.85rem;
    font-variant-numeric: tabular-nums;
  }
  .name {
    flex: 1;
    min-width: 0;
    font-size: 0.9rem;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .prog {
    position: absolute;
    top: 3px;
    height: 46px;
    box-sizing: border-box;
    display: flex;
    flex-direction: column;
    justify-content: center;
    padding: 0 8px;
    overflow: hidden;
    font: inherit;
    text-align: left;
    color: var(--text);
    background: var(--block);
    border: 1px solid transparent;
    border-radius: 6px;
    cursor: pointer;
    contain: strict;
    font-variant-numeric: tabular-nums;
  }
  .prog b,
  .prog small {
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .prog b {
    font-weight: 500;
    font-size: 0.88rem;
  }
  .prog small {
    color: var(--muted);
    font-size: 0.75rem;
  }
  .prog:hover {
    background: var(--block-hover);
    border-color: var(--accent-soft);
  }
  .prog.air {
    background: color-mix(in srgb, var(--accent) 14%, var(--block));
  }
  .prog.playing {
    border-color: var(--accent);
  }
  .prog.none {
    color: var(--muted);
    font-style: italic;
  }
  .prog.clip {
    border-left: 3px solid var(--muted);
    border-top-left-radius: 0;
    border-bottom-left-radius: 0;
  }
  .prog.sel {
    outline: 2px solid var(--accent);
    outline-offset: -2px;
  }
  .now {
    position: absolute;
    top: 0;
    bottom: 0;
    width: 2px;
    background: var(--accent);
    z-index: 1;
    pointer-events: none;
  }
  @media (max-width: 700px) {
    .filters {
      flex-direction: column;
      align-items: stretch;
    }
    .search {
      width: 100%;
    }
    .guide {
      height: auto;
    }
    .preview {
      flex-direction: column;
    }
    .dock,
    .ph {
      width: 100%;
    }
    .ph {
      height: auto;
      padding: 12px;
    }
    .info {
      height: auto;
      max-height: none;
    }
    .grid {
      flex: none;
      height: 60vh;
    }
    .logo {
      display: none;
    }
  }
</style>
