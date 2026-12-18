<script>
  // Phase 2 TV Home (TV only; desktop keeps the Dashboard). Search on top (CatSearch), then up to ROWS_MAX rows:
  // Continue watching, Live now, Recently added movies / series, My list, the profile's tvRows groups, Recordings
  // (only with something to play). No billboard. Row data and order: homerows.js (pure, tested).
  // DOM contract (tvnav / other chunks rely on it): root .tvhome, search first in the DOM, each row
  // section.tvrow[data-row=<key>], cards are plain links (OK = their href) in a [data-nav-list] box, the first
  // card is [data-nav-first] (initial focus: OK plays at once, Up = search).
  // Snappy: one read per source on open (all in parallel, server-cached, one state write); again only on a
  // Continue watching change, a player close, a tab return after a minute, or the rows' own wake time (next
  // programme end / game start). Rows render a window of cards that grows as the focus nears its end; fixed
  // card boxes (no shift), lazy images, rows skip layout off screen (content-visibility). No timers per card.
  import { tick } from 'svelte';
  import CatSearch from './CatSearch.svelte';
  import { t, need } from './i18n.svelte.js';
  import { buildRows, sourcesOf, watchFromResume } from './homerows.js';
  import { kidOf } from './profiles.svelte.js';
  import { CW, isGone, contKey, hideCont, markWatched, openActs } from './watch.svelte.js';
  import { V, play } from './vod.svelte.js';
  import { playRec } from './dvr.svelte.js';
  import { okFull } from './tvcfg.js';

  need('search', 'watch'); // CatSearch strings + the Continue watching hold menu (App passes them too)

  const KID = kidOf(); // a profile switch reloads the page
  const SRC = sourcesOf(KID);
  const STALE = 60000; // ms: a tab return after this reads again
  const WAKE_MIN = 30000;
  const WAKE_MAX = 15 * 60000;
  const WIN0 = 8; // cards rendered per row at first
  const WIN_STEP = 6;

  let d = $state.raw(null); // {tv, watch, movies, series, mylist, recs}
  let at = $state(Date.now() / 1000); // live progress clock (set per read, never ticks)
  let win = $state({}); // row key -> cards rendered
  let root = $state(null);
  let tvDenied = false; // no device token (browser in TV mode): Continue watching from /api/playback
  let readAt = 0;

  async function getJson(url, signal) {
    const r = await fetch(url, { signal });
    if (r.status === 401 || r.status === 403) return { denied: true };
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    return r.json();
  }
  async function readTv(signal) {
    if (!tvDenied) {
      const j = await getJson('/api/tv/rows', signal);
      if (!j.denied) return { tv: j, watch: null };
      tvDenied = true;
    }
    const p = await getJson('/api/playback', signal);
    return { tv: null, watch: p.denied ? [] : watchFromResume(p.resume) };
  }
  // keys: the sources to read again (null = all). Failures keep the last good answer of that source.
  async function read(keys, signal) {
    const want = SRC.filter((s) => !keys || keys.includes(s.key));
    const got = await Promise.allSettled(want.map((s) => (s.key === 'tv' ? readTv(signal) : getJson(s.url, signal))));
    if (signal.aborted) return;
    const next = { ...(d || {}) };
    want.forEach((s, i) => {
      const r = got[i];
      if (r.status !== 'fulfilled') return;
      if (s.key === 'tv') Object.assign(next, r.value);
      else next[s.key] = r.value.denied ? null : r.value;
    });
    readAt = Date.now();
    at = readAt / 1000;
    d = next;
  }

  // reads: on open, on a tab return after STALE, at the rows' wake time (live rows only)
  let ctl = null;
  let wakeT = null;
  function load(keys = null) {
    ctl?.abort();
    ctl = new AbortController();
    read(keys, ctl.signal).catch(() => {});
  }
  $effect(() => {
    load();
    const vis = () => !document.hidden && Date.now() - readAt > STALE && load();
    document.addEventListener('visibilitychange', vis);
    return () => {
      ctl?.abort();
      clearTimeout(wakeT);
      document.removeEventListener('visibilitychange', vis);
    };
  });
  $effect(() => {
    const w = d?.tv?.wake;
    clearTimeout(wakeT);
    if (!w) return;
    const ms = Math.min(WAKE_MAX, Math.max(WAKE_MIN, w * 1000 - Date.now() + 2000));
    wakeT = setTimeout(() => !document.hidden && load(['tv']), ms);
  });
  // Continue watching changed (removed / marked watched elsewhere): read the watch rows again
  let cwN = CW.n;
  $effect(() => {
    const n = CW.n;
    if (n === cwN) return;
    cwN = n;
    const tm = setTimeout(() => load(['tv']), 400); // the server write lands first
    return () => clearTimeout(tm);
  });
  // the player closed: its last position report lands a moment later, read again then
  let hadPlayer = false;
  $effect(() => {
    if (V.id) return void (hadPlayer = true);
    if (!hadPlayer) return;
    hadPlayer = false;
    const tm = setTimeout(() => load(['tv', 'mylist']), 1500);
    return () => clearTimeout(tm);
  });

  // just removed from Continue watching (a whole series hides by its sid: watch.contKey)
  const gone = (k, id, sid) => isGone(k, id) || (sid != null && isGone('series', sid));
  const rows = $derived.by(() => {
    CW.n; // a hide shows at once (isGone)
    return d ? buildRows(d, { kid: KID, t, full: okFull(), at, gone }) : [];
  });
  const shownOf = (r) => Math.min(r.cards.length, win[r.key] || WIN0);
  // focus near the end of the rendered window: render the next cards (one state write per step)
  function grow(r, e) {
    const i = +(e.target?.closest?.('[data-i]')?.getAttribute('data-i') ?? -1);
    const n = shownOf(r);
    if (i >= 0 && i >= n - 3 && n < r.cards.length) win[r.key] = Math.min(r.cards.length, n + WIN_STEP);
  }
  // tvnav focus restore (Back to Home) asks for a card past the window ('tvwant', detail = its index): render it
  // (+3 so the grow above does not fire at once); tvnav focuses it next frame, or the last card if it is gone
  function want(r, i) {
    const n = shownOf(r);
    if (i >= n && n < r.cards.length) win[r.key] = Math.min(r.cards.length, i + 4);
  }

  // first data: nothing focused yet (tvnav's page entry came before the rows) -> the first card
  let entered = false;
  $effect(() => {
    if (entered || !rows.length) return;
    entered = true;
    tick().then(() => {
      const a = document.activeElement;
      if ((a && a !== document.body) || window.zappTV?.pending?.()) return; // tvnav's route restore places it
      const el = root?.querySelector('[data-nav-first]');
      if (el) (window.zappTV?.focus || ((x) => x.focus({ preventScroll: true })))(el);
    });
  });

  // Continue watching long press: Resume / Details, then (not for kids) Remove / Mark watched
  function hold(c, card) {
    const { item } = c;
    openActs(card, [
      { label: t('watch.resume'), run: () => play(item.kind, item.id) },
      ...(c.info ? [{ label: t('watch.details'), run: () => (location.hash = c.info) }] : []),
      ...(c.clear
        ? [
            { label: t('watch.hide'), run: () => hideCont(...contKey(item)) },
            { label: t('watch.markWatched'), run: () => markWatched([item], true) },
          ]
        : []),
    ]);
  }
  const recClick = (c) => (e) => {
    if (playRec(c.rec)) e.preventDefault();
  };
  const hide = (e) => (e.currentTarget.style.visibility = 'hidden');
</script>

<!-- data-nav-wait: tvnav's route focus restore waits for the rows (not the search box while they load) -->
<div class="tvhome" bind:this={root} data-nav-wait={d ? undefined : ''}>
  <div class="srch"><CatSearch /></div>
  {#if d && !rows.length}
    <div class="empty">
      <p>{t('tvhome.empty')}</p>
      <a href="#/live">{t('tvhome.openLive')}</a>
    </div>
  {:else if !d}
    <!-- quiet, static placeholder (no shimmer); fades in only when the read is slow, so a fast open never flashes -->
    <div class="wait" aria-busy="true" aria-label={t('tvhome.loading')}>
      <span class="wt"></span>
      <div class="wr"><span></span><span></span><span></span><span></span><span></span></div>
    </div>
  {/if}
  <div class="rows" data-nav-list>
    {#each rows as r, ri (r.key)}
      <section class="tvrow" class:wide={r.wide} data-row={r.key} aria-label={r.title}>
        <h2>{r.title}</h2>
        <div class="sc" role="group" data-nav-win onfocusin={(e) => grow(r, e)} ontvwant={(e) => want(r, +e.detail)}>
          {#each r.cards.slice(0, shownOf(r)) as c, i (c.key)}
            <a
              class="card lift"
              href={c.href}
              data-i={i}
              data-nav-first={(ri === 0 && i === 0) || undefined}
              data-hold={c.item ? '' : undefined}
              ontvhold={c.item ? (e) => hold(c, e.currentTarget) : undefined}
              onclick={c.rec ? recClick(c) : undefined}
              aria-label={[c.name, c.label].filter(Boolean).join(', ')}
            >
              <div class="art lift-art" class:logo={!c.img && c.logo}>
                {#if c.img}
                  <!-- the name sits under the picture: shows while it loads and stays if it fails -->
                  <span class="ph" aria-hidden="true">{c.name}</span>
                  <img src={c.img} alt="" loading="lazy" decoding="async" onerror={hide} />
                {:else if c.logo}
                  <img class="lg" src={c.logo} alt="" loading="lazy" decoding="async" onerror={hide} />
                {:else}
                  <span class="ph" aria-hidden="true">{c.name}</span>
                {/if}
                {#if c.live}<span class="pill">{t('tvhome.livePill')}</span>{/if}
                {#if c.prog != null}<div class="pbar"><div style:transform={`scaleX(${c.prog})`}></div></div>{/if}
              </div>
              <span class="txt" aria-hidden="true"><b>{c.name}</b>{#if c.label}<small>{c.label}</small>{/if}</span>
            </a>
          {/each}
        </div>
      </section>
    {/each}
  </div>
</div>

<style>
  /* Old WebView safe (Fire TV 118): no :has, inset, aspect-ratio or container queries; fixed card boxes in rem
     (TV text size scales them, so the 2:3 / 16:9 sizes hold), one layer per card at most (no will-change), no
     shadows / filters / blur on cards. Focus look (ring + small scale) lives in tv.css (.tvhome rules). */
  .tvhome {
    padding: 0.25rem 0 2rem;
  }
  .srch {
    max-width: 36rem;
    margin: 0 0 0.75rem;
  }
  .rows {
    display: block;
  }
  .tvrow {
    margin: 0 0 1rem;
    content-visibility: auto;
    contain-intrinsic-size: auto 19rem;
  }
  .tvrow.wide {
    contain-intrinsic-size: auto 14.5rem;
  }
  h2 {
    margin: 0 0 0.1rem;
    padding: 0 0.1rem;
    font-size: 1.3rem;
    font-weight: 600;
    line-height: 1.3;
    letter-spacing: 0.01em;
    color: var(--text);
  }
  /* room on every side for the ring + the 1.04 focus scale (nothing clips, nothing shifts) */
  .sc {
    display: flex;
    overflow-x: auto;
    overflow-y: hidden;
    padding: 0.6rem 0.5rem 0.5rem;
    margin: 0 -0.5rem;
    scrollbar-width: none;
  }
  .sc::-webkit-scrollbar {
    display: none;
  }
  .card {
    flex: none;
    display: block;
    width: 8.5rem;
    margin-right: 1rem;
    color: inherit;
    text-decoration: none;
  }
  .wide .card {
    width: 15rem;
  }
  .art {
    position: relative;
    height: 12.75rem; /* 2:3 */
    border-radius: 0.5rem;
    overflow: hidden;
    background: var(--hover, #22262d);
  }
  .wide .art {
    height: 8.4375rem; /* 16:9 */
  }
  .art img {
    position: absolute;
    top: 0;
    left: 0;
    width: 100%;
    height: 100%;
    max-width: none;
    object-fit: cover;
  }
  /* channel / recording logos: contained on a calm surface, never cropped */
  .art.logo {
    background: var(--surface, #181b20);
  }
  .art img.lg {
    top: 20%;
    left: 20%;
    width: 60%;
    height: 60%;
    object-fit: contain;
  }
  .ph {
    position: absolute;
    top: 0;
    left: 0;
    right: 0;
    bottom: 0;
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 0.75rem;
    text-align: center;
    font-size: 0.85rem;
    font-weight: 600;
    line-height: 1.3;
    color: var(--muted);
    overflow: hidden;
  }
  .pill {
    position: absolute;
    top: 0.4rem;
    left: 0.4rem;
    padding: 0.05rem 0.35rem;
    border-radius: 0.25rem;
    font-size: 0.65rem;
    font-weight: 700;
    letter-spacing: 0.04em;
    background: #d93a3a;
    color: #fff;
  }
  /* thin progress line flush with the art's bottom edge */
  .pbar {
    position: absolute;
    left: 0;
    right: 0;
    bottom: 0;
    height: 3px;
    background: rgba(255, 255, 255, 0.22);
  }
  .pbar > div {
    height: 100%;
    background: var(--accent);
    transform-origin: left;
  }
  .txt {
    display: block;
    padding: 0.45rem 0.1rem 0;
    line-height: 1.3;
  }
  .txt b,
  .txt small {
    display: block;
    overflow: hidden;
    white-space: nowrap;
    text-overflow: ellipsis;
  }
  .txt b {
    font-size: 0.85rem;
    font-weight: 500;
    color: var(--text);
  }
  .txt small {
    margin-top: 0.1rem;
    font-size: 0.75rem;
    color: var(--muted);
  }
  .empty {
    margin: 3rem 0;
    text-align: center;
    color: var(--muted);
  }
  .empty p {
    margin: 0 0 1rem;
    font-size: 1.05rem;
  }
  .empty a {
    display: inline-block;
    padding: 0.5rem 1.25rem;
    border-radius: 999px;
    background: var(--hover, #22262d);
    color: var(--text);
    text-decoration: none;
    font-weight: 600;
  }
  /* loading: static blocks, hidden for the first 0.6 s (one opacity step, no loop) */
  .wait {
    padding: 0.6rem 0 0;
    opacity: 0;
    animation: tvh-in 0.3s ease 0.6s forwards;
  }
  .wt {
    display: block;
    width: 11rem;
    height: 1.1rem;
    margin: 0 0 1rem;
    border-radius: 0.3rem;
    background: var(--hover, #22262d);
  }
  .wr {
    display: flex;
    overflow: hidden;
  }
  .wr span {
    flex: none;
    width: 15rem;
    height: 8.4375rem;
    margin-right: 1rem;
    border-radius: 0.5rem;
    background: var(--surface, #181b20);
  }
  @keyframes tvh-in {
    to {
      opacity: 1;
    }
  }
  @media (prefers-reduced-motion: reduce) {
    .wait {
      animation: none;
      opacity: 1;
    }
  }
</style>
