<script module>
  const last = {}; // kind -> cards of the last visit: a remount (Back) shows them at once, no layout jump
</script>

<script>
  // Movies / Series page: Continue watching, minimal. One large card (the latest in-progress title of this
  // kind) and up to MAX - 1 smaller ones (the rest: View all), each with a "more" button (remove from the row, mark watched).
  // Few focus stops on purpose (TV). OK opens the title page (Resume is there). Data: GET /api/vod/continue
  // (server-cached, local tables); again after a change (CW.n) or when the player closes (V.id).
  import { t } from './i18n.svelte.js';
  import { V, play } from './vod.svelte.js';
  import { TV } from './tv.js';
  import { contProg } from './catrows.js';
  import { extItem } from './extplayer.js';
  import { CW, contKey, hideCont, markWatched, openActs, isGone } from './watch.svelte.js';

  let { kind } = $props(); // 'movie' | 'episode'
  const MAX = TV ? 6 : 8; // the rest: View all (My Zapp > Continue watching)
  const ALL = '#/myzapp/continue';
  // svelte-ignore state_referenced_locally
  let items = $state.raw(last[kind]?.items || []);
  // svelte-ignore state_referenced_locally
  let more1 = $state(!!last[kind]?.more); // more than MAX: View all link
  // 1.1.2: a card just hidden goes at once (CW.n bumps before the request; a failed one bumps it back)
  const vis = $derived((CW.n, items.filter((c) => !isGone(...contKey(c)))));

  $effect(() => {
    CW.n;
    V.id; // player closed: its last report moved the spot
    const ctl = new AbortController();
    let again = 0;
    const get = () =>
      fetch(`/api/vod/continue?kind=${kind}`, { signal: ctl.signal })
        .then((r) => {
          // next-up episode lists still loading on the server: ask once more a little later
          if (r.headers.get('X-Zapp-Pending') && !again) again = setTimeout(get, 2500);
          return r.ok ? r.json() : [];
        })
        .then((d) => {
          const a = Array.isArray(d) ? d : [];
          items = a.slice(0, MAX);
          more1 = a.length > MAX;
          last[kind] = { items, more: more1 };
        })
        .catch(() => {});
    get();
    return () => (ctl.abort(), clearTimeout(again));
  });
  // arrows inside the row: card -> its more button -> next card (the button sits on the card, so the D-pad's
  // spatial pick would skip it); Up / Down and the row ends stay with the page nav
  function key(e) {
    const d = e.key === 'ArrowRight' ? 1 : e.key === 'ArrowLeft' ? -1 : 0;
    if (!d || e.defaultPrevented) return;
    const all = [...e.currentTarget.querySelectorAll('.card, .more')];
    const n = all[all.indexOf(e.target) + d];
    if (!n) return;
    e.preventDefault();
    n.focus();
  }

  const thumb = (c) => (c.backdrop ? c.backdrop.replace('/api/vod/image/backdrop/', '/api/vod/image/card/') : c.poster || '');
  const hrefOf = (c) => (c.kind === 'episode' ? (c.sid ? `#/vod/series/${c.sid}` : null) : `#/vod/movie/${c.id}`);
  function left(c) {
    if (c.next) return t('watch.nextEp'); // next up: the series' next episode, not started
    const m = Math.max(1, Math.round((c.dur - c.pos) / 60));
    return t('watch.left', { time: m >= 60 ? `${Math.floor(m / 60)}h ${m % 60}m` : `${m}m` });
  }
  const acts = (c) => [
    { label: t('watch.hide'), run: () => hideCont(...contKey(c)) },
    { label: t('watch.markWatched'), run: () => markWatched([{ kind: c.kind, id: c.id, sid: c.sid }], true) },
    ...(more1 ? [{ label: t('watch.viewAll'), run: () => (location.hash = ALL) }] : []),
  ];
  function more(e, c) {
    openActs(e.currentTarget, acts(c));
  }
  // TV: long press (hold OK) on a card, tvnav.js 'tvhold': Resume / details first (harmless if OK is still down)
  function hold(e, c) {
    const h = hrefOf(c);
    openActs(e.currentTarget, [
      { label: t('watch.resume'), run: () => play(c.kind, c.id) },
      ...extItem(t, c.kind, c.id),
      ...(h ? [{ label: t('watch.details'), run: () => (location.hash = h) }] : []),
      ...acts(c),
    ]);
  }
  const ctx = (e, c) => {
    e.preventDefault();
    more({ currentTarget: e.currentTarget.parentElement.querySelector('.more') }, c);
  };
  const hide = (e) => (e.currentTarget.style.visibility = 'hidden');
</script>

{#if vis.length}
  <section class="cw" aria-label={t('watch.continue')}>
    <h2>{t('watch.continue')}{#if more1}<a class="all" data-nav-skip href={ALL}>{t('watch.viewAll')}</a>{/if}</h2>
    <!-- svelte-ignore a11y_no_noninteractive_element_interactions (arrow keys between the cards) -->
    <div class="row" role="group" onkeydown={key}>
      {#each vis as c, i (c.kind + c.id)}
        <div class="cc" class:big={i === 0}>
          <a class="card" href={hrefOf(c)} data-hold={TV ? '' : undefined} ontvhold={(e) => hold(e, c)} oncontextmenu={(e) => ctx(e, c)} aria-label={[c.name, c.sub, left(c)].filter(Boolean).join(', ')}>
            <div class="art">
              {#if thumb(c)}<img src={thumb(c)} alt="" decoding="async" onerror={hide} />{/if}
              <div class="txt" aria-hidden="true">
                <b>{c.name || ''}</b>
                <small>{[c.sub, left(c)].filter(Boolean).join(' · ')}</small>
              </div>
              <div class="pbar"><i style:transform={`scaleX(${contProg(c) || 0})`}></i></div>
            </div>
          </a>
          <button class="more" type="button" tabindex={TV ? -1 : undefined} aria-label={t('watch.more')} title={t('watch.more')} onclick={(e) => more(e, c)}>
            <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="5" cy="12" r="2" /><circle cx="12" cy="12" r="2" /><circle cx="19" cy="12" r="2" /></svg>
          </button>
        </div>
      {/each}
    </div>
  </section>
{/if}

<style>
  .cw {
    padding: 4px 0 14px;
  }
  h2 {
    margin: 0 0 8px;
    font-size: 0.95rem;
    font-weight: 600;
    display: flex;
    align-items: baseline;
    gap: 14px;
  }
  .all {
    font-size: 0.8rem;
    font-weight: 500;
    color: var(--muted);
    text-decoration: none;
    border-radius: 6px;
  }
  .all:hover,
  .all:focus-visible {
    color: var(--accent);
  }
  .row {
    display: flex;
    gap: 14px;
    align-items: flex-end;
    flex-wrap: wrap;
  }
  .cc {
    position: relative;
    flex: none;
    width: 240px;
  }
  .cc.big {
    width: 400px;
    max-width: 100%;
  }
  .card {
    display: block;
    color: #fff;
    text-decoration: none;
    border-radius: 10px;
  }
  .art {
    position: relative;
    aspect-ratio: 16 / 9;
    border-radius: 10px;
    overflow: hidden;
    background: var(--hover);
  }
  .art img {
    width: 100%;
    height: 100%;
    object-fit: cover;
    display: block;
  }
  .txt {
    position: absolute;
    inset: auto 0 0 0;
    padding: 28px 12px 12px;
    background: linear-gradient(transparent, rgb(0 0 0 / 0.82));
    display: flex;
    flex-direction: column;
    gap: 2px;
    min-width: 0;
  }
  .txt b {
    font-size: 0.9rem;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .big .txt b {
    font-size: 1.15rem;
  }
  .txt small {
    font-size: 0.75rem;
    opacity: 0.85;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .pbar {
    position: absolute;
    left: 0;
    right: 0;
    bottom: 0;
    height: 4px;
    background: rgb(255 255 255 / 0.25);
  }
  .pbar i {
    display: block;
    height: 100%;
    background: var(--accent);
    transform-origin: left;
  }
  .card:focus-visible {
    outline: 3px solid var(--accent);
    outline-offset: 2px;
  }
  .more {
    position: absolute;
    top: 8px;
    right: 8px;
    width: 32px;
    height: 32px;
    display: grid;
    place-items: center;
    padding: 0;
    border: 0;
    border-radius: 50%;
    background: rgb(0 0 0 / 0.6);
    color: #fff;
    cursor: pointer;
    opacity: 0;
  }
  .cc:hover .more,
  .more:focus-visible,
  .card:focus-visible + .more {
    opacity: 1;
  }
  .more:focus-visible {
    outline: 3px solid var(--accent);
    outline-offset: 1px;
  }
  .more svg {
    width: 18px;
    height: 18px;
    fill: currentColor;
  }
  :global(html.tv) .more {
    opacity: 1;
  }
  @media (hover: none) {
    .more {
      opacity: 1;
    }
  }
</style>
