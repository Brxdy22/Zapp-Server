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
      hls = new Hls({ liveDurationInfinity: true });
      hls.loadSource(src);
      hls.attachMedia(video);
    } else {
      video.src = src;
    }
    video.play().catch(() => {});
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
    <video bind:this={video} controls autoplay></video>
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
