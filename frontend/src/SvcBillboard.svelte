<script>
  // Streaming service box billboard: the Spotlight (Billboard.svelte, same slides via slides.js) with the
  // service's top titles (GET /api/vod/shelf?id=svc:<name>:hero, one page, shared Shelf cache + ETag).
  // Fetched only once the box comes within ~800px of the viewport; until then a fixed-size placeholder
  // (same box as the billboard, no shift). Billboard itself pauses its rotation while off screen.
  import Billboard from './Billboard.svelte';
  import { getPage } from './Shelf.svelte';
  import { kindName, artFirst, titleSlide, stable } from './slides.js';
  import { t } from './i18n.svelte.js';

  let { name, top = null } = $props();

  let items = $state.raw([]);
  let status = $state('idle'); // idle | ok | err
  let root = $state(null);

  $effect(() => {
    if (!root) return;
    let dead = false;
    const io = new IntersectionObserver(
      (es) => {
        if (!es.some((e) => e.isIntersecting)) return;
        io.disconnect();
        getPage(`svc:${name}:hero`, null, 0)
          .then((j) => {
            if (dead) return;
            items = (j.items || []).filter((c) => c.id != null);
            status = 'ok';
          })
          .catch(() => !dead && (status = 'err'));
      },
      { rootMargin: '800px' },
    );
    io.observe(root);
    return () => {
      dead = true;
      io.disconnect();
    };
  });

  const keep = stable();
  const slides = $derived.by(() => {
    const rank = (c) => top?.get(`${c.kind}:${c.id}`);
    return keep(
      artFirst(items).map((c) =>
        titleSlide(c, t('catalog.svc.popOnKind', { name, kind: kindName(c.kind) }), [c.tag, rank(c) ? t('catalog.slide.topRank', { n: rank(c) }) : ''], `s:${name}`),
      ),
    );
  });
</script>

{#if status === 'idle'}
  <div class="ph" bind:this={root} aria-hidden="true"></div>
{:else if slides.length}
  <div class="sb"><Billboard {slides} label={t('catalog.svc.popularOn', { name })} /></div>
{/if}

<style>
  /* same box as Billboard .slides: nothing moves when the slides land */
  .ph {
    aspect-ratio: 16 / 7;
    min-height: 320px;
    max-height: 620px;
    width: 100%;
    border-radius: 14px;
    background: var(--surface);
    margin-bottom: 14px;
  }
  .sb {
    margin-bottom: 14px;
  }
  @media (max-width: 560px) {
    .ph {
      aspect-ratio: auto;
      height: 420px;
      min-height: 0;
    }
  }
</style>
