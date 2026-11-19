<script>
  // Collection page (#/collection/<key>?n=<raw name>, own lazy chunk): header (art of the most popular part,
  // name, years, count, Play next) + every library part in year order as a Shelf grid (the View all grid;
  // static tiles, finished ones dimmed). GET /api/vod/collection (cached Body; by key, else by name).
  // Back: history back when we came from a page (title page row / chip), else the Movies tab.
  import Shelf from './Shelf.svelte';
  import { seed, back, play, PL, loadPlayed } from './vod.svelte.js';
  import { seedOf } from './similar.js';
  import { collUrl, collTiles, nextPart, getColl, dropColl } from './coll.js';
  import { t, tp } from './i18n.svelte.js';

  let { key = '', name = '' } = $props();

  let d = $state.raw(null);
  let err = $state(0); // 0 | 404 | 1
  $effect(() => {
    let alive = true;
    let timer = 0;
    const url = collUrl(key, name);
    // header art on its way (server fetches it once in the background): ask again twice, art only
    const later = (x, n) => {
      if (!x?.later || !alive || n > 2) return;
      timer = setTimeout(() => {
        dropColl(url);
        getColl(url)
          .then((y) => {
            if (!alive || !y) return;
            if (y.art && d && !d.art) d = { ...d, art: y.art };
            later(y, n + 1);
          })
          .catch(() => {});
      }, n * 1500);
    };
    getColl(url)
      .then((x) => alive && (x ? ((d = x), later(x, 1)) : (err = 404)))
      .catch(() => alive && (err = 1));
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  });
  $effect(() => loadPlayed());

  const tiles = $derived(d ? collTiles(d.parts, null, null, PL.ok ? PL.d.m : null) : null);
  const nx = $derived(nextPart(tiles));
  const years = $derived(d?.y0 ? (d.y1 && d.y1 !== d.y0 ? `${d.y0}–${d.y1}` : `${d.y0}`) : '');
  const pick = (c) => seed.set(`${c.kind}:${c.id}`, seedOf(c));
</script>

<div class="cpage">
  <header>
    {#if d?.art}<img class="bg" src={d.art} alt="" decoding="async" />{/if}
    <div class="shade"></div>
    <button class="back" onclick={() => back('#/movies')} aria-label={t('coll.back')}>
      <svg viewBox="0 0 24 24"><path d="M15 5l-7 7 7 7" /></svg> {t('coll.back')}
    </button>
    <div class="info">
      <h1>{d?.title || name.replace(/\s*collection\s*$/i, '') || ' '}</h1>
      {#if d}
        <p class="facts">{[years, tp('coll.parts', d.n)].filter(Boolean).join(' · ')}</p>
        {#if nx}
          <div class="acts" data-nav-list>
            <button class="play" data-nav-first onclick={() => (pick(nx), play('movie', nx.id))}>
              <svg viewBox="0 0 24 24"><path d="M7 5l12 7-12 7z" /></svg>
              {t('coll.playNext', { name: nx.name })}
            </button>
          </div>
        {/if}
      {:else if err}
        <p class="facts" role="status">{t(err === 404 ? 'coll.notFound' : 'coll.error')}</p>
      {/if}
    </div>
  </header>
  {#if !err}
    <Shelf items={tiles} wait={!tiles} grid portrait onpick={pick} />
  {/if}
</div>

<style>
  header {
    position: relative;
    margin: -16px -16px 18px;
    min-height: 220px;
    display: flex;
    align-items: flex-end;
    overflow: hidden;
  }
  .bg {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    object-fit: cover;
    object-position: center 25%;
  }
  .shade {
    position: absolute;
    inset: 0;
    background:
      linear-gradient(to top, var(--bg) 0%, color-mix(in srgb, var(--bg) 60%, transparent) 50%, transparent 100%),
      linear-gradient(to right, color-mix(in srgb, var(--bg) 85%, transparent) 0%, transparent 70%);
  }
  .back {
    position: absolute;
    top: 16px;
    left: 16px;
    z-index: 2;
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 6px 12px 6px 8px;
    color: var(--text);
    background: color-mix(in srgb, var(--surface) 70%, transparent);
    border: 1px solid var(--border);
    border-radius: 999px;
    font: inherit;
    font-size: 0.85rem;
    cursor: pointer;
  }
  .back:hover {
    background: var(--hover);
  }
  .info {
    position: relative;
    padding: 64px 24px 18px;
    min-width: 0;
  }
  h1 {
    margin: 0 0 6px;
    font-size: clamp(1.5rem, 3vw, 2.4rem);
    line-height: 1.1;
  }
  .facts {
    margin: 0;
    color: var(--muted);
    font-size: 0.92rem;
  }
  .acts {
    margin-top: 14px;
    display: flex;
    gap: 10px;
  }
  .play {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    min-height: 44px;
    padding: 10px 24px 10px 18px;
    font: inherit;
    font-weight: 600;
    color: var(--on-accent);
    background: var(--accent);
    border: 0;
    border-radius: 999px;
    cursor: pointer;
    max-width: 100%;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .play:hover {
    filter: brightness(1.1);
  }
  svg {
    flex: none;
    width: 18px;
    height: 18px;
    fill: none;
    stroke: currentColor;
    stroke-width: 2;
    stroke-linecap: round;
    stroke-linejoin: round;
  }
  .play svg {
    fill: currentColor;
  }
  @media (max-width: 700px) {
    .info {
      padding: 56px 16px 14px;
    }
  }
</style>
