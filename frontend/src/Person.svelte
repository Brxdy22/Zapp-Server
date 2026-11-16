<script module>
  const cache = new Map(); // tmdb person id -> page data (only once the catalogue index was ready)
</script>

<script>
  // Cast page (own lazy chunk): photo, bio, and the person's movies and series
  // that are in the user's catalogue (matched server-side by tmdb id).
  import { seed, back } from './vod.svelte.js';
  import { t } from './i18n.svelte.js';

  let { id } = $props();

  // svelte-ignore state_referenced_locally (App remounts this page per id)
  let d = $state.raw(cache.get(id) ?? null);
  let err = $state(0); // 0 | 404 | 1 (other)
  const error = $derived(!err ? '' : t(err === 404 ? 'person.notFound' : 'person.error'));
  let more = $state(false);

  $effect(() => {
    if (cache.has(id)) return;
    let alive = true;
    let tm = 0;
    let tries = 0;
    const get = () =>
      fetch(`/api/vod/person/${id}`)
        .then((r) => (r.ok ? r.json() : Promise.reject(r.status)))
        .then((x) => {
          if (!alive) return;
          d = x;
          if (x.ready) cache.set(id, x);
          else if (!x.error && tries++ < 60) tm = setTimeout(get, 3000); // catalogue index still building
        })
        .catch((e) => alive && (err = e === 404 ? 404 : 1));
    get();
    return () => {
      alive = false;
      clearTimeout(tm);
    };
  });

  const img = (kind, p) => `/api/vod/image/${kind}/${p.replace(/^\//, '')}`;
  const date = (s) => {
    const dt = s && new Date(s + 'T00:00:00');
    return dt && !isNaN(dt) ? dt.toLocaleDateString(undefined, { year: 'numeric', month: 'long', day: 'numeric' }) : '';
  };
  const born = $derived(
    d ? [d.birthday && t('person.born', { date: date(d.birthday) }), d.place, d.deathday && t('person.died', { date: date(d.deathday) })].filter(Boolean).join(' · ') : '',
  );
</script>

<div class="page">
  <button class="back" onclick={() => back()} aria-label={t('title.back')}>
    <svg viewBox="0 0 24 24"><path d="M15 5l-7 7 7 7" /></svg> {t('title.back')}
  </button>

  <header>
    <div class="photo">
      {#if d?.photo}<img src={img('profile', d.photo)} alt="" decoding="async" />{/if}
    </div>
    <div class="info">
      <h1>{d?.name ?? (error ? '' : t('vodfilter.loading'))}</h1>
      {#if d?.dept}<div class="meta">{d.dept}</div>{/if}
      {#if born}<div class="meta">{born}</div>{/if}
      {#if d?.bio}
        <p class="bio" class:open={more}>{d.bio}</p>
        {#if d.bio.length > 420}
          <button class="more" onclick={() => (more = !more)}>{more ? t('person.less') : t('person.more')}</button>
        {/if}
      {/if}
      {#if error || d?.error}<p class="meta">{error || t('person.noTmdb')}</p>{/if}
    </div>
  </header>

  {#snippet grid(list, kind)}
    <div class="grid" data-nav-list>
      {#each list as m (m.id)}
        <a class="card" href={`#/vod/${kind}/${m.id}`} title={m.name} onclick={() => seed.set(`${kind}:${m.id}`, m)}>
          <div class="poster">
            {#if m.poster}<img src={`/api/vod/poster/${m.poster}`} alt="" loading="lazy" decoding="async" />{/if}
          </div>
          <div class="name">{m.name}</div>
          <div class="sub">{m.year ?? ''}{m.role ? ` · ${m.role}` : ''}</div>
        </a>
      {/each}
    </div>
  {/snippet}

  {#if d && !d.error}
    <h2>
      {t('person.movies')}
      <span class="count">
        {#if d.ready}{t('person.moviesOf', { n: d.items.length, total: d.credits })}{:else}{t('person.matching')}{/if}
      </span>
    </h2>
    {@render grid(d.items, 'movie')}
    {#if d.ready && !d.items.length}<p class="meta">{t('person.noMovies')}</p>{/if}
    {#if d.series?.length || (d.ready && d.tv_credits)}
      <h2 class="second">
        {t('person.series')}
        <span class="count">{t('person.seriesOf', { n: d.series.length, total: d.tv_credits })}</span>
      </h2>
      {@render grid(d.series, 'series')}
      {#if !d.series.length}<p class="meta">{t('person.noSeries')}</p>{/if}
    {/if}
  {/if}
</div>

<style>
  .page {
    height: 100%;
    overflow-y: auto;
    overscroll-behavior: contain;
  }
  .back {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 6px 12px 6px 8px;
    margin-bottom: 16px;
    color: var(--text);
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 999px;
    font: inherit;
    font-size: 0.85rem;
    cursor: pointer;
  }
  .back:hover {
    background: var(--hover);
  }
  header {
    display: flex;
    gap: 24px;
    align-items: flex-start;
    margin-bottom: 24px;
  }
  .photo {
    flex: none;
    width: 160px;
    aspect-ratio: 2 / 3;
    border-radius: 10px;
    overflow: hidden;
    background: var(--block);
  }
  .photo img {
    width: 100%;
    height: 100%;
    object-fit: cover;
    display: block;
  }
  .info {
    min-width: 0;
    max-width: 75ch;
  }
  h1 {
    margin: 0 0 6px;
    font-size: clamp(1.4rem, 3vw, 2.2rem);
  }
  .meta,
  .count {
    color: var(--muted);
    font-size: 0.88rem;
  }
  .count {
    font-weight: 400;
    margin-left: 8px;
  }
  .bio {
    margin: 12px 0 0;
    line-height: 1.5;
    white-space: pre-line;
    display: -webkit-box;
    -webkit-line-clamp: 6;
    line-clamp: 6;
    -webkit-box-orient: vertical;
    overflow: hidden;
  }
  .bio.open {
    display: block;
  }
  .more {
    margin-top: 6px;
    padding: 0;
    background: none;
    border: 0;
    color: var(--accent);
    font: inherit;
    font-size: 0.85rem;
    cursor: pointer;
  }
  h2 {
    font-size: 1.05rem;
    margin: 0 0 12px;
  }
  h2.second {
    margin-top: 28px;
  }
  .grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(132px, 1fr));
    gap: 16px 12px;
  }
  .card {
    color: var(--text);
    text-decoration: none;
    min-width: 0;
  }
  .poster {
    aspect-ratio: 2 / 3;
    border-radius: 8px;
    overflow: hidden;
    background: var(--block);
  }
  .poster img {
    width: 100%;
    height: 100%;
    object-fit: cover;
    display: block;
  }
  .card:hover .poster,
  .card:focus-visible .poster {
    outline: 2px solid var(--accent);
  }
  .name {
    font-size: 0.82rem;
    margin-top: 6px;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .sub {
    font-size: 0.72rem;
    color: var(--muted);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  svg {
    width: 18px;
    height: 18px;
    fill: none;
    stroke: currentColor;
    stroke-width: 2;
    stroke-linecap: round;
    stroke-linejoin: round;
  }
  @media (max-width: 700px) {
    .page {
      height: auto;
    }
    header {
      flex-direction: column;
      gap: 14px;
    }
    .photo {
      width: 120px;
    }
  }
</style>
