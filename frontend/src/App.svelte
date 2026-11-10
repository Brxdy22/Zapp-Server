<script>
  import Hls from 'hls.js';

  let data = $state({ channels: [], groups: [] });
  let error = $state('');
  let current = $state(null);
  let video;
  let hls;

  const grouped = $derived(
    data.groups.map((g) => ({ ...g, channels: data.channels.filter((c) => c.group_id === g.id) }))
  );

  $effect(() => {
    fetch('/api/channels')
      .then((r) => (r.ok ? r.json() : Promise.reject(r.status)))
      .then((d) => (data = d))
      .catch(() => (error = 'could not load channels'));
  });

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
</script>

<main>
  <aside>
    {#if error}<p>{error}</p>{/if}
    {#each grouped as g (g.id)}
      <h3>{g.name}</h3>
      {#each g.channels as ch (ch.id)}
        <button class:on={current?.id === ch.id} onclick={() => play(ch)}>
          {#if ch.logo_id}<img src={`/api/logo/${ch.logo_id}`} alt="" loading="lazy" onerror={(e) => (e.currentTarget.style.visibility = 'hidden')} />{/if}
          <span>{ch.number ?? ''} {ch.name}</span>
        </button>
      {/each}
    {/each}
  </aside>
  <section>
    <!-- svelte-ignore a11y_media_has_caption -->
    <video bind:this={video} controls autoplay onplay={resume} onpause={() => (wasPaused = true)}></video>
    {#if current}<p>{current.name}</p>{/if}
  </section>
</main>

<style>
  :global(body) {
    margin: 0;
    font-family: system-ui, sans-serif;
    background: #111;
    color: #eee;
  }
  main {
    display: flex;
    height: 100vh;
  }
  aside {
    width: 320px;
    overflow-y: auto;
    border-right: 1px solid #333;
  }
  h3 {
    margin: 0.8rem 0.5rem 0.2rem;
    font-size: 0.8rem;
    color: #999;
  }
  button {
    display: flex;
    align-items: center;
    gap: 0.5rem;
    width: 100%;
    padding: 0.3rem 0.5rem;
    background: none;
    border: 0;
    color: inherit;
    text-align: left;
    cursor: pointer;
  }
  button:hover,
  button.on {
    background: #2a2a2a;
  }
  img {
    width: 32px;
    height: 24px;
    object-fit: contain;
  }
  section {
    flex: 1;
    padding: 1rem;
  }
  video {
    width: 100%;
    max-height: 80vh;
    background: #000;
  }
</style>
