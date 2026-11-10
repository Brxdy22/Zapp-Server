<script>
  import Hls from 'hls.js';

  let { channelId = null } = $props();

  let data = $state({ channels: [], groups: [] });
  let error = $state('');
  let current = $state(null);
  let group = $state(null);
  let query = $state('');
  let sel = $state(0);
  let video;
  let listEl;
  let hls;

  const groupName = $derived(Object.fromEntries(data.groups.map((g) => [g.id, g.name])));
  const filtered = $derived.by(() => {
    const q = query.trim().toLowerCase();
    return data.channels.filter(
      (c) =>
        (group === null || c.group_id === group) &&
        (!q || c.name.toLowerCase().includes(q) || String(c.number ?? '').startsWith(q))
    );
  });

  $effect(() => {
    fetch('/api/channels')
      .then((r) => (r.ok ? r.json() : Promise.reject(r.status)))
      .then((d) => (data = d))
      .catch(() => (error = 'Could not load channels.'));
  });

  // Route -> playback (also restores a bookmarked channel once the list loads)
  $effect(() => {
    const id = channelId;
    const ch = data.channels.find((c) => c.id === id);
    if (ch && current?.id !== ch.id) play(ch);
  });

  $effect(() => {
    if (sel >= filtered.length) sel = Math.max(0, filtered.length - 1);
  });

  $effect(() => () => hls?.destroy());

  function choose(ch) {
    location.hash = `#/live/${ch.id}`;
  }

  function play(ch) {
    current = ch;
    const src = `/api/live/${ch.id}/index.m3u8`;
    if (hls) hls.destroy();
    hls = null;
    if (Hls.isSupported()) {
      const h = (hls = new Hls({ liveSyncDurationCount: 3 }));
      let tries = 0;
      h.on(Hls.Events.FRAG_BUFFERED, () => (tries = 0));
      h.on(Hls.Events.ERROR, (_, d) => {
        if (!d.fatal) return;
        if (tries++ > 5) return h.destroy();
        if (d.type === Hls.ErrorTypes.MEDIA_ERROR) h.recoverMediaError();
        else setTimeout(() => h === hls && h.startLoad(-1), 1000);
      });
      h.loadSource(src);
      h.attachMedia(video);
    } else {
      video.src = src;
    }
    video.play().catch(() => {});
  }

  // Resume after pause: reload and jump to live edge if the window moved past us.
  let wasPaused = false;
  function resume() {
    if (!hls || !wasPaused) return;
    wasPaused = false;
    hls.startLoad(-1);
    const edge = hls.liveSyncPosition;
    const start = video.seekable.length ? video.seekable.start(0) : 0;
    if (edge != null && video.currentTime < start) video.currentTime = edge;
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

  const hide = (e) => (e.currentTarget.style.visibility = 'hidden');
</script>

<div class="live">
  <div class="player">
    <!-- svelte-ignore a11y_media_has_caption -->
    <video
      bind:this={video}
      controls
      autoplay
      onplay={resume}
      onpause={() => (wasPaused = true)}
    ></video>
  </div>

  <div class="now">
    {#if current}
      <div class="logo">
        {#if current.logo_id}<img src={`/api/logo/${current.logo_id}`} alt="" onerror={hide} />{/if}
      </div>
      <span class="num">{current.number ?? ''}</span>
      <strong>{current.name}</strong>
      <span class="muted">{groupName[current.group_id] ?? ''}</span>
    {:else}
      <span class="muted">Pick a channel</span>
    {/if}
  </div>

  <div class="filters">
    <input type="search" placeholder="Search name or number" bind:value={query} onkeydown={onKey} />
    <div class="chips">
      <button class="chip" class:on={group === null} onclick={() => (group = null)}>All</button>
      {#each data.groups as g (g.id)}
        <button class="chip" class:on={group === g.id} onclick={() => (group = g.id)}>{g.name}</button>
      {/each}
    </div>
  </div>

  {#if error}<p class="muted pad">{error}</p>{/if}
  <!-- svelte-ignore a11y_no_noninteractive_tabindex, a11y_no_noninteractive_element_interactions -->
  <ul class="list" bind:this={listEl} tabindex="0" onkeydown={onKey} aria-label="Channels">
    {#each filtered as ch, i (ch.id)}
      <li>
        <button
          class="row"
          class:playing={current?.id === ch.id}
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
  .player {
    flex: none;
    display: flex;
    justify-content: center;
    background: #000;
    border-radius: var(--radius);
    overflow: hidden;
  }
  video {
    width: 100%;
    max-height: 55vh;
    aspect-ratio: 16 / 9;
    background: #000;
    display: block;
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
