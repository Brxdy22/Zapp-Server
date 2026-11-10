<script>
  import { P, play, dockTarget } from './player.svelte.js';
  import { D, loadData, inGroup, FAV } from './data.svelte.js';
  import Star from './Star.svelte';
  import Splitter from './Splitter.svelte';
  const liveDef = () => innerHeight * 0.55;

  let { channelId = null } = $props();

  let group = $state(null);
  let query = $state('');
  let sel = $state(0);
  let listEl;

  const groupName = $derived(Object.fromEntries(D.groups.map((g) => [g.id, g.name])));
  const filtered = $derived.by(() => {
    const q = query.trim().toLowerCase();
    return D.channels.filter(
      (c) =>
        inGroup(c, group) &&
        (!q || c.name.toLowerCase().includes(q) || String(c.number ?? '').startsWith(q))
    );
  });

  $effect(() => {
    loadData();
  });

  // Route -> playback (also restores a bookmarked channel once the list loads)
  $effect(() => {
    const id = channelId;
    const ch = D.channels.find((c) => c.id === id);
    if (ch && id !== P.handled) {
      P.handled = id;
      if (P.ch?.id !== id) play(ch);
    }
  });

  $effect(() => {
    if (sel >= filtered.length) sel = Math.max(0, filtered.length - 1);
  });

  function choose(ch) {
    const h = `#/live/${ch.id}`;
    if (location.hash === h) {
      P.handled = ch.id;
      if (P.ch?.id !== ch.id) play(ch);
    } else location.hash = h;
  }

  function onKey(e) {
    if (!filtered.length) return;
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      sel = Math.min(filtered.length - 1, Math.max(0, sel + (e.key === 'ArrowDown' ? 1 : -1)));
      listEl?.children[sel]?.scrollIntoView({ block: 'nearest' });
    } else if (e.key === 'Enter') {
      e.preventDefault();
      choose(filtered[sel]);
    }
  }

  const hide = (e) => (e.P.chTarget.style.visibility = 'hidden');
</script>

<div class="live">
  <div class="dock" use:dockTarget style={P.dockH ? `--dock-h:${P.dockH}px` : ''}></div>
  {#if !P.floating}<Splitter def={liveDef} />{/if}
  {#if P.floating && P.ch}
    <div class="popped muted">
      Playing in mini player
      <button class="pop" onclick={() => (P.floating = false)}>Dock player</button>
    </div>
  {/if}

  <div class="now">
    {#if P.ch}
      <div class="logo">
        {#if P.ch.logo_id}<img src={`/api/logo/${P.ch.logo_id}`} alt="" onerror={hide} />{/if}
      </div>
      <span class="num">{P.ch.number ?? ''}</span>
      <strong>{P.ch.name}</strong>
      <span class="muted">{groupName[P.ch.group_id] ?? ''}</span>
      <button class="pop" onclick={() => (P.floating = !P.floating)}>
        {P.floating ? 'Dock' : 'Pop out'}
      </button>
    {:else}
      <span class="muted">Pick a channel</span>
    {/if}
  </div>

  <div class="filters">
    <input type="search" placeholder="Search name or number" bind:value={query} onkeydown={onKey} />
    <div class="chips">
      <button class="chip" class:on={group === FAV} onclick={() => (group = FAV)}>Favourites</button>
      <button class="chip" class:on={group === null} onclick={() => (group = null)}>All</button>
      {#each D.groups as g (g.id)}
        <button class="chip" class:on={group === g.id} onclick={() => (group = g.id)}>{g.name}</button>
      {/each}
    </div>
  </div>

  {#if D.error}<p class="muted pad">{D.error}</p>{/if}
  <!-- svelte-ignore a11y_no_noninteractive_tabindex, a11y_no_noninteractive_element_interactions -->
  <ul class="list" bind:this={listEl} tabindex="0" onkeydown={onKey} aria-label="Channels">
    {#each filtered as ch, i (ch.id)}
      <li>
        <button
          class="row"
          class:playing={P.ch?.id === ch.id}
          class:sel={i === sel}
          onclick={() => {
            sel = i;
            choose(ch);
          }}
        >
          <span class="logo">
            {#if ch.logo_id}<img src={`/api/logo/${ch.logo_id}`} alt="" loading="lazy" onerror={hide} />{/if}
          </span>
          <span class="num">{ch.number ?? ''}</span>
          <span class="name">{ch.name}</span>
          <span class="muted grp">{groupName[ch.group_id] ?? ''}</span>
        </button>
        <Star id={ch.id} /> 
      </li>
    {/each}
  </ul>
</div>

<style>
  .live {
    display: flex;
    flex-direction: column;
    gap: 12px;
    height: 100%;
    min-height: 0;
  }
  .dock {
    flex: none;
  }
  .dock:empty {
    display: none;
  }
  .popped {
    display: flex;
    align-items: center;
    gap: 12px;
    flex: none;
    padding: 8px 14px;
    border: 1px dashed var(--border);
    border-radius: var(--radius);
  }
  .pop {
    margin-left: auto;
    flex: none;
    padding: 5px 12px;
    font: inherit;
    font-size: 0.85rem;
    color: var(--accent);
    background: none;
    border: 1px solid var(--accent);
    border-radius: 999px;
    cursor: pointer;
  }
  .pop:hover {
    background: var(--accent-soft);
  }
  .now {
    flex: none;
    display: flex;
    align-items: center;
    gap: 12px;
    padding: 10px 14px;
    background: var(--surface);
    border-radius: var(--radius);
    min-width: 0;
  }
  .now strong {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .logo {
    flex: none;
    width: 40px;
    height: 28px;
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
    min-width: 3ch;
    color: var(--accent);
    font-variant-numeric: tabular-nums;
  }
  .muted {
    color: var(--muted);
  }
  .pad {
    margin: 0;
  }
  .filters {
    flex: none;
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  input {
    width: 100%;
    box-sizing: border-box;
    padding: 9px 12px;
    font: inherit;
    color: var(--text);
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--radius);
  }
  .chips {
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
  .list {
    flex: 1;
    min-height: 160px;
    overflow-y: auto;
    margin: 0;
    padding: 4px;
    list-style: none;
    background: var(--surface);
    border-radius: var(--radius);
  }
  .list li {
    display: flex;
    align-items: center;
  }
  .row {
    display: flex;
    align-items: center;
    gap: 12px;
    width: 100%;
    padding: 6px 10px;
    font: inherit;
    color: inherit;
    text-align: left;
    background: none;
    border: 0;
    border-radius: 8px;
    cursor: pointer;
  }
  .row:hover,
  .row.sel {
    background: var(--hover);
  }
  .row.playing {
    background: var(--accent-soft);
    box-shadow: inset 3px 0 0 var(--accent);
  }
  .name {
    flex: 1;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .grp {
    flex: none;
    font-size: 0.85rem;
  }
  @media (max-width: 700px) {
    .grp {
      display: none;
    }
    .live {
      height: auto;
    }
    .list {
      flex: none;
      max-height: 60vh;
    }
  }
</style>
