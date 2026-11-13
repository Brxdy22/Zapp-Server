<script>
  // Dashboard Catalog tab: genre tiles (Apple TV style "Browse" row). GET /api/vod/shelf?id=genres (one
  // page, server-cached per index generation, shared Shelf page cache), fetched only once the row comes
  // within ~800px of the viewport. Each tile: the genre's most popular poster in greyscale under a tinted
  // overlay (fixed hue per genre, catrows.genreHue), the name bottom-left; opens the Movies / Series list
  // filtered to that genre. Fixed 2:3 boxes (no shift), lazy images, arrow keys move between tiles.
  import { t } from './i18n.svelte.js';
  import { lift } from './lift.js';
  import { getPage } from './Shelf.svelte';
  import { genreHue, genreHref } from './catrows.js';

  const SKEL = [0, 1, 2, 3, 4, 5, 6];
  let tiles = $state.raw([]);
  let status = $state('idle'); // idle | ok | err
  let root = $state(null);
  let scroller = $state(null);
  const hide = (e) => (e.currentTarget.style.visibility = 'hidden');

  $effect(() => {
    if (!root) return;
    let dead = false;
    const io = new IntersectionObserver(
      (es) => {
        if (!es.some((e) => e.isIntersecting)) return;
        io.disconnect();
        getPage('genres', null, 0)
          .then((j) => {
            if (dead) return;
            tiles = j.items || [];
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

  function key(e) {
    const d = e.key === 'ArrowRight' ? 1 : e.key === 'ArrowLeft' ? -1 : 0;
    const a = d && e.target.closest?.('.g');
    if (!a) return;
    const all = [...scroller.querySelectorAll('.g')];
    const n = all[all.indexOf(a) + d];
    if (!n) return;
    e.preventDefault();
    n.focus();
  }
</script>

<div class="gt" class:shelf-void={status !== 'idle' && !tiles.length} bind:this={root}>
  {#if status === 'ok' && !tiles.length}
    <!-- nothing: the locked layout hides the box (.shelf-void) -->
  {:else if status === 'err'}
    <p class="none">{t('common.unreachable')}</p>
  {:else}
    <!-- svelte-ignore a11y_no_noninteractive_element_interactions (arrow keys move between the tile links) -->
    <div class="sc" bind:this={scroller} onkeydown={key} role="group" aria-label={t('catalog.box.genres')} use:lift>
      {#if status === 'ok'}
        {#each tiles as g (g.name)}
          <a class="g lift" href={genreHref(g.name, g.kind)} aria-label={t('catalog.genreAria', { name: g.name })} style:--h={genreHue(g.name)}>
            <div class="art lift-art">
              {#if g.poster || g.backdrop}<img src={g.poster || g.backdrop} alt="" loading="lazy" decoding="async" onerror={hide} />{/if}
              <span class="tint" aria-hidden="true"></span>
              <span class="nm" aria-hidden="true">{g.name}</span>
            </div>
          </a>
        {/each}
      {:else}
        {#each SKEL as i (i)}<div class="g sk" aria-hidden="true"><div class="art"></div></div>{/each}
      {/if}
    </div>
  {/if}
</div>

<style>
  .gt {
    min-width: 0;
    container-type: inline-size;
    content-visibility: auto;
    contain-intrinsic-size: auto 300px;
    --gap: 10px;
  }
  .none {
    margin: 0;
    font-size: 13px;
    color: var(--muted);
  }
  .sc {
    --n: 3.2;
    display: flex;
    gap: var(--gap);
    overflow-x: auto;
    overscroll-behavior-x: contain;
    scroll-snap-type: x proximity;
    scroll-behavior: smooth;
    scrollbar-width: none;
    padding: 8px 0 14px;
  }
  .sc::-webkit-scrollbar {
    display: none;
  }
  @container (min-width: 520px) {
    .sc {
      --n: 4.3;
    }
  }
  @container (min-width: 780px) {
    .sc {
      --n: 5.3;
    }
  }
  @container (min-width: 1040px) {
    .sc {
      --n: 6.3;
    }
  }
  @container (min-width: 1400px) {
    .sc {
      --n: 8.2;
    }
  }
  .g {
    flex: none;
    width: calc((100cqw - var(--gap) * (var(--n) - 1)) / var(--n));
    color: #fff;
    text-decoration: none;
    scroll-snap-align: start;
    outline: none;
  }
  .art {
    position: relative;
    aspect-ratio: 2 / 3;
    border-radius: 10px;
    overflow: hidden;
    background: hsl(var(--h, 220) 55% 32%);
  }
  .sk .art {
    background: var(--hover);
    opacity: 0.6;
  }
  .art img {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    max-width: none;
    object-fit: cover;
    filter: grayscale(1) contrast(1.05);
  }
  /* tint: the genre colour over the greyscale art (colour blend), darker towards the name */
  .tint {
    position: absolute;
    inset: 0;
    background: linear-gradient(0deg, hsl(var(--h, 220) 70% 22% / 0.95) 0%, hsl(var(--h, 220) 75% 45% / 0.55) 55%, hsl(var(--h, 220) 80% 55% / 0.35) 100%);
    mix-blend-mode: normal;
  }
  .nm {
    position: absolute;
    left: 10px;
    right: 10px;
    bottom: 10px;
    font-size: clamp(13px, 1.3cqw, 17px);
    font-weight: 800;
    line-height: 1.15;
    text-shadow: 0 1px 3px rgb(0 0 0 / 0.5);
    overflow-wrap: anywhere;
  }
  .g:focus-visible .art {
    outline: 3px solid var(--accent);
    outline-offset: 2px;
  }
  @media (prefers-reduced-motion: reduce) {
    .sc {
      scroll-behavior: auto;
    }
  }
</style>
