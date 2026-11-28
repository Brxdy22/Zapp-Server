<script module>
  // dev111 (F3): row answers by URL (5 min, in-flight shared; a finished index build, VG.n, misses), so a remount or
  // the same filter twice never asks twice. The browser revalidates with the ETag (no-cache): usually a 304.
  import { VG } from './vod.svelte.js';
  const TTL = 300000;
  const cache = new Map();
  function getRow(url) {
    const k = `${url}|${VG.n}`;
    const c = cache.get(k);
    if (c && Date.now() - c.t < TTL) return c.p;
    const p = fetch(url).then((r) => {
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      return r.json();
    });
    p.catch(() => cache.delete(k));
    cache.set(k, { t: Date.now(), p });
    while (cache.size > 40) cache.delete(cache.keys().next().value);
    return p;
  }
</script>

<script>
  // One saved smart row on the Catalog home: one request (GET /api/vod/<kind>/row, the grid's query, first 20,
  // kid cap on the server), only once within ~800 px of the viewport and in idle time (after first paint). Title
  // links to the grid with the filter ("See all"). No match (stale genre, nothing left): the row hides.
  import Shelf from './Shelf.svelte';
  import { whenIdle } from './similar.js';
  import { rowUrl, rowHref } from './smartrows.js';

  let { row } = $props();
  const url = $derived(rowUrl(row));
  let cards = $state.raw(null); // null = not here yet
  let gone = $state(false);
  let root = $state(null);

  const card = (m, kind) => ({
    ...m,
    key: `${kind}:${m.id}`,
    kind,
    poster: m.poster ? `/api/vod/poster/${m.poster}` : null,
  });

  $effect(() => {
    const u = url;
    const kind = row.kind;
    if (!root) return;
    let dead = false;
    let stop = null;
    const io = new IntersectionObserver(
      (es) => {
        if (!es.some((e) => e.isIntersecting)) return;
        io.disconnect();
        stop = whenIdle(() =>
          getRow(u).then(
            (j) => {
              if (dead) return;
              const it = Array.isArray(j.items) ? j.items : [];
              cards = it.map((m) => card(m, kind));
              gone = !it.length;
            },
            () => !dead && (gone = true),
          ),
        );
      },
      { rootMargin: '800px' },
    );
    io.observe(root);
    return () => {
      dead = true;
      io.disconnect();
      stop?.();
    };
  });
</script>

<div class="sr" class:gone bind:this={root} data-smart={row.id}>
  {#if !gone}
    <Shelf items={cards} wait={!cards} title={row.name} all={rowHref(row)} portrait />
  {/if}
</div>

<style>
  .gone {
    display: none;
  }
</style>
