<script module>
  const tmdb = new Map(); // '<sid>:<season>' -> TMDB episode data by episode number
</script>

<script>
  // Seasons + episodes of the series page (own lazy chunk). Dispatcharr's list
  // renders at once; TMDB names, stills, plots and runtimes of the picked
  // season fill in. An episode click plays it (an in-progress one resumes at its saved spot).
  import { play, PL, clock } from './vod.svelte.js';
  import { t } from './i18n.svelte.js';

  let { sid, seasons, pick = null, playing = null } = $props();

  // svelte-ignore state_referenced_locally (first season: the one Play would start)
  let sn = $state(pick?.s ?? seasons[0]?.n);
  const season = $derived(seasons.find((x) => x.n === sn) || seasons[0]);
  let extra = $state.raw(tmdb.get(`${sid}:${sn}`) || null);

  $effect(() => {
    const k = `${sid}:${season.n}`;
    extra = tmdb.get(k) || null;
    if (extra) return;
    let alive = true;
    fetch(`/api/vod/series/${sid}/season/${season.n}`)
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .then((d) => {
        tmdb.set(k, d.episodes || {});
        if (alive) extra = d.episodes || {};
      })
      .catch(() => {});
    return () => (alive = false);
  });

  // per-row labels, hoisted (one lookup per language change, not per episode)
  const L = $derived({ watched: t('vodfilter.watch.watched'), playing: t('providers.playing'), watchedLow: t('title.watchedLow') });
  const img = (p) => `/api/vod/image/still/${p.replace(/^\//, '')}`;
  const mins = (s) => (s ? `${Math.max(1, Math.round(s / 60))}m` : '');
  const day = (s) => {
    const t = s && new Date(s + 'T00:00:00');
    return t && !isNaN(t) ? t.toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' }) : '';
  };
  // long seasons (daily shows): first PAGE rows until asked
  const PAGE = 100;
  let all = $state(false);
  // TMDB names first (Dispatcharr's are often just 'Episode 3' or not English)
  const rows = $derived(
    (all ? season.eps : season.eps.slice(0, PAGE)).map((e) => {
      const tm = extra?.[String(e.n)];
      return {
        ...e,
        title: tm?.name || e.name || t('title.episode', { n: e.n }),
        text: tm?.plot || e.plot,
        still: tm?.still ? img(tm.still) : e.img ? `/api/vod/still/${e.id}` : '',
        len: tm?.runtime ? `${tm.runtime}m` : mins(e.dur),
        date: day(tm?.air || e.air),
      };
    }),
  );
</script>

<section class="eps">
  <div class="head">
    <h2>{t('title.episodes')}</h2>
    {#if seasons.length > 1}
      <div class="seasons" role="tablist" aria-label={t('title.seasonsAria')}>
        {#each seasons as x (x.n)}
          <button role="tab" aria-selected={x.n === season.n} class:on={x.n === season.n} onclick={() => ((sn = x.n), (all = false))}>
            {x.name}<small>{x.eps.length}</small>
          </button>
        {/each}
      </div>
    {:else}
      <span class="muted">{season.name}</span>
    {/if}
  </div>
  <ol>
    {#each rows as e (e.id)}
      {@const pm = PL.d.e[e.id]}
      <li>
        <button class="ep" class:now={playing === e.id} onclick={() => play('episode', e.id)} title={pm?.[3] ? t('title.resumeTip', { name: e.title, time: clock(pm[3]) }) : t('recent.play', { name: e.title })}>
          <div class="still">
            {#if e.still}<img src={e.still} alt="" loading="lazy" decoding="async" />{/if}
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M8 5l11 7-11 7z" /></svg>
            {#if pm}{#if pm[0] >= 1}<span class="pl" title={L.watched}>✓</span>{:else}<span class="bar"><i style:width={`${pm[0] * 100}%`}></i></span>{/if}{/if}
          </div>
          <div class="txt">
            <div class="t"><span class="n">{e.n}.</span> {e.title}</div>
            <div class="m">{[e.len, e.date].filter(Boolean).join(' · ')}{playing === e.id ? ` · ${L.playing}` : pm?.[0] >= 1 ? ` · ${L.watchedLow}` : pm?.[3] ? ` · ${t('title.resumeLow', { time: clock(pm[3]) })}` : ''}</div>
            {#if e.text}<p>{e.text}</p>{/if}
          </div>
        </button>
      </li>
    {/each}
  </ol>
  {#if !all && season.eps.length > PAGE}
    <button class="all" onclick={() => (all = true)}>{t('title.showAll', { n: season.eps.length })}</button>
  {/if}
</section>

<style>
  .eps {
    padding: 8px 40px 24px;
  }
  .head {
    display: flex;
    align-items: center;
    gap: 14px;
    flex-wrap: wrap;
    margin-bottom: 12px;
  }
  h2 {
    font-size: 1.05rem;
    margin: 0;
  }
  .seasons {
    display: flex;
    gap: 6px;
    overflow-x: auto;
    scrollbar-width: none;
    min-width: 0;
    max-width: 100%;
  }
  .seasons button {
    flex: none;
    padding: 5px 12px;
    border-radius: 999px;
    border: 1px solid var(--border);
    background: transparent;
    color: var(--text);
    font: inherit;
    font-size: 0.8rem;
    cursor: pointer;
    white-space: nowrap;
  }
  .seasons button.on {
    background: var(--accent-soft);
    border-color: var(--accent);
    color: var(--accent);
  }
  .seasons small {
    margin-left: 6px;
    opacity: 0.65;
    font-size: 0.7rem;
  }
  .muted {
    color: var(--muted);
    font-size: 0.85rem;
  }
  ol {
    list-style: none;
    margin: 0;
    padding: 0;
    display: grid;
    gap: 6px;
    max-width: 1100px;
  }
  .ep {
    display: flex;
    gap: 14px;
    width: 100%;
    padding: 8px;
    text-align: left;
    color: var(--text);
    background: none;
    border: 1px solid transparent;
    border-radius: 10px;
    font: inherit;
    cursor: pointer;
    content-visibility: auto;
    contain-intrinsic-size: auto 104px;
  }
  .ep:hover,
  .ep:focus-visible {
    background: var(--hover);
  }
  .ep.now {
    border-color: var(--accent);
  }
  .still {
    position: relative;
    flex: none;
    width: 160px;
    aspect-ratio: 16 / 9;
    border-radius: 6px;
    overflow: hidden;
    background: var(--block);
  }
  .pl {
    position: absolute;
    top: 6px;
    right: 6px;
    width: 20px;
    height: 20px;
    border-radius: 50%;
    background: var(--accent);
    color: #fff;
    font-size: 12px;
    line-height: 20px;
    text-align: center;
    box-shadow: 0 1px 3px #0008;
  }
  .bar {
    position: absolute;
    left: 0;
    right: 0;
    bottom: 0;
    height: 3px;
    background: #0009;
  }
  .bar i {
    display: block;
    height: 100%;
    background: var(--accent);
  }
  .still img {
    width: 100%;
    height: 100%;
    object-fit: cover;
    display: block;
  }
  .still svg {
    position: absolute;
    inset: 0;
    margin: auto;
    width: 30px;
    height: 30px;
    fill: #fff;
    opacity: 0;
    filter: drop-shadow(0 1px 3px #000);
    transition: opacity 0.15s;
  }
  .ep:hover svg,
  .ep:focus-visible svg {
    opacity: 0.9;
  }
  .txt {
    min-width: 0;
  }
  .t {
    font-size: 0.92rem;
    font-weight: 600;
  }
  .n {
    color: var(--muted);
    font-weight: 400;
  }
  .m {
    font-size: 0.75rem;
    color: var(--muted);
    margin-top: 2px;
  }
  p {
    margin: 6px 0 0;
    font-size: 0.82rem;
    line-height: 1.4;
    color: var(--muted);
    display: -webkit-box;
    -webkit-line-clamp: 2;
    line-clamp: 2;
    -webkit-box-orient: vertical;
    overflow: hidden;
  }
  .all {
    margin-top: 10px;
    padding: 6px 14px;
    border-radius: 999px;
    border: 1px solid var(--border);
    background: var(--surface);
    color: var(--text);
    font: inherit;
    font-size: 0.85rem;
    cursor: pointer;
  }
  @media (max-width: 700px) {
    .eps {
      padding: 8px 16px 20px;
    }
    .still {
      width: 112px;
    }
  }
</style>
