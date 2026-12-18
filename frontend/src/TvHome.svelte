<script>
  // Phase 2 TV Home (TV only; desktop keeps the Dashboard), Apple TV style (1.1.6): a small search pill top
  // right (CatSearch), a full-width hero billboard (backdrop fading into the page, title, one meta line, synopsis
  // when the rows carry one, Play + More info), then up to ROWS_MAX rows overlapping the hero's foot: Continue
  // watching, Live now, Recently added movies / series, My list, the profile's tvRows groups, Recordings (only
  // with something to play). Row + hero data and order: homerows.js (pure, tested; each card carries its hero h).
  // 1.2.0.1: kid profiles too (rows kid-capped), up to 9 rows, synopsis from /api/tv/rows ov, a series' Play =
  // its Continue watching episode.
  // Hero: the first Continue watching card (else the first with a backdrop), then the focused card, 250 ms after
  // the focus settles (one timer). Its backdrop (the card's 1280 px file) is decoded off screen first, then fades
  // in over the old one (opacity on one layer, old layer dropped at the end); no backdrop = a gradient + the
  // poster / logo. No extra reads: only what the row answers carry. No video, no autoplay.
  // DOM contract (tvnav / other chunks rely on it): root .tvhome, search first in the DOM, then the hero
  // (.thero, buttons a.hbtn), each row section.tvrow[data-row=<key>], cards are plain links (OK = their href) in
  // a [data-nav-list] box, the first card is [data-nav-first] (initial focus: OK plays at once, Up = hero
  // buttons, Up again = search).
  // Snappy: one read per source on open (all in parallel, server-cached, one state write); again only on a
  // Continue watching change, a player close, a tab return after a minute, or the rows' own wake time (next
  // programme end / game start). Rows render a window of cards that grows as the focus nears its end; fixed
  // card boxes (no shift), lazy images, rows skip layout off screen (content-visibility). No timers per card.
  import { tick, untrack } from 'svelte';
  import CatSearch from './CatSearch.svelte';
  import { t, need } from './i18n.svelte.js';
  import { buildRows, sourcesOf, watchFromResume, heroPick, cardOf } from './homerows.js';
  import { kidOf } from './profiles.svelte.js';
  import { CW, isGone, contKey, hideCont, markWatched, openActs } from './watch.svelte.js';
  import { V, play } from './vod.svelte.js';
  import { playRec } from './dvr.svelte.js';
  import { okFull, npWarm } from './tvcfg.js';

  need('search', 'watch'); // CatSearch strings + the Continue watching hold menu (App passes them too)

  const KID = kidOf(); // a profile switch reloads the page
  const SRC = sourcesOf(KID);
  const STALE = 60000; // ms: a tab return after this reads again
  const WAKE_MIN = 30000;
  const WAKE_MAX = 15 * 60000;
  const WIN0 = 8; // cards rendered per row at first
  const WIN_STEP = 6;
  const HERO_MS = 250; // the hero follows the focus once it settles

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
      clearTimeout(heroT);
      hseq++; // a backdrop still decoding lands nowhere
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
  // ---------- hero ----------
  let hc = $state.raw(null); // the hero's card (its h)
  let ly = $state.raw([]); // backdrop layers, newest last (two only while the new one fades in)
  let heroT = null;
  let hseq = 0;
  const still = () => typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches;
  function setHero(c) {
    if (!c?.h) return;
    hc = c;
    const h = c.h;
    const k = h.bd || `a:${h.art || ''}`;
    if (ly.length && ly[ly.length - 1].k === k) return; // same picture: text only
    const n = ++hseq;
    const put = (bd) => {
      if (n !== hseq) return; // a newer hero came first
      const L = { k, n, bd, art: bd ? null : h.art, logo: h.logo };
      ly = ly.length && !still() ? [ly[ly.length - 1], L] : [L];
    };
    if (!h.bd) return put(null);
    // decode off screen first (the same request the <img> then reuses): the fade never shows a half image
    const im = new Image();
    im.decoding = 'async';
    im.src = h.bd;
    if (im.decode) im.decode().then(() => put(h.bd), () => put(null));
    else (im.onload = () => put(h.bd)), (im.onerror = () => put(null));
  }
  // first rows / a re-read: keep the hero's title when it is still there (fresh data), else pick again
  $effect(() => {
    const rs = rows;
    untrack(() => {
      if (!rs.length) return void ((hc = null), (ly = []));
      setHero((hc && cardOf(rs, hc.key)) || heroPick(rs));
    });
  });
  // a card took the focus: its title once the focus settles (one timer, no read)
  function heroFocus(e) {
    const a = e.target?.closest?.('a.card[data-i]');
    const key = a?.closest('section.tvrow')?.getAttribute('data-row');
    if (key == null) return;
    clearTimeout(heroT);
    heroT = setTimeout(() => {
      const c = rows.find((r) => r.key === key)?.cards[+a.getAttribute('data-i')];
      setHero(c);
      // 1.2.1-dev1: a card that plays (title, recording, channel): npVer 10+ app builds its player now (tvcfg npWarm)
      const p = c?.h?.play;
      if (p && (p.kind || p.rec || p.href?.startsWith('#/live/'))) npWarm();
    }, HERO_MS);
  }
  const dropOld = (L) => () => ly.length > 1 && ly[ly.length - 1] === L && (ly = [L]);
  // Play: a title plays / resumes at once (the player reads its saved spot), a recording through playRec, a
  // channel / series page by its href
  function heroPlay(e) {
    const p = hc?.h?.play;
    if (!p) return;
    if (p.rec) {
      if (playRec(p.rec)) e.preventDefault();
    } else if (p.kind) {
      e.preventDefault();
      play(p.kind, p.id);
    }
  }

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
<div class="tvhome" class:hashero={!!hc} bind:this={root} data-nav-wait={d ? undefined : ''}>
  <div class="srch"><CatSearch /></div>
  {#if hc}
    {@const h = hc.h}
    <section class="thero" aria-label={h.name}>
      <div class="bg" aria-hidden="true">
        {#each ly as l (l.n)}
          <div class="ly" onanimationend={dropOld(l)}>
            {#if l.bd}
              <img class="bd" src={l.bd} alt="" decoding="async" />
            {:else if l.art}
              <img class="side" class:lg={l.logo} src={l.art} alt="" decoding="async" onerror={hide} />
            {/if}
          </div>
        {/each}
        <div class="shade"></div>
      </div>
      <div class="hx">
        <h2 class="ht">{h.name}</h2>
        {#if h.meta.length}<p class="meta">{h.meta.join(' · ')}</p>{/if}
        {#if h.prog != null}<div class="hp"><div style:transform={`scaleX(${h.prog})`}></div></div>{/if}
        {#if h.ov}<p class="ov">{h.ov}</p>{/if}
        <div class="hbtns">
          {#if h.play.href}
            <a class="hbtn" href={h.play.href} onclick={heroPlay}>
              <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 5l12 7-12 7z" /></svg>{h.play.label}
            </a>
          {/if}
          {#if h.info}
            <a class="hbtn" href={h.info}>
              <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2a10 10 0 100 20 10 10 0 000-20zm1 15h-2v-6h2zm0-8h-2V7h2z" /></svg>{t('tvhome.more')}
            </a>
          {/if}
        </div>
      </div>
    </section>
  {/if}
  {#if d && !rows.length}
    <div class="empty">
      <p>{t('tvhome.empty')}</p>
      <a href="#/live">{t('tvhome.openLive')}</a>
    </div>
  {:else if !d}
    <!-- quiet, static placeholder (no shimmer); fades in only when the read is slow, so a fast open never flashes -->
    <div class="wait" aria-busy="true" aria-label={t('tvhome.loading')}>
      <span class="wh"></span>
      <span class="wt"></span>
      <div class="wr"><span></span><span></span><span></span><span></span><span></span></div>
    </div>
  {/if}
  <div class="rows" data-nav-list onfocusin={heroFocus}>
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
     filters / blur anywhere. Card focus look (lift 1.08 + soft shadow) and the hero button focus live in tv.css
     (.tvhome rules). */
  /* --tvg: the left gutter from main's left edge (main clips there, overflow hidden, the rail is next to it):
     the hero text, the row titles and the first card all start on it. 1.75rem = room for the focus lift of the
     widest card (17rem x 0.04 = 0.68rem) + its edge + shadow (tv.css, about 1rem). rem, so it grows with the TV
     text size like the cards do (main's 16 px padding does not; 1.25rem past it was cut at big text sizes). */
  .tvhome {
    --tvg: 1.75rem;
    position: relative;
    padding: 0.25rem 0 2rem;
  }
  /* search: a small pill top right over the hero (first in the DOM); it widens while it has the focus (its
     own box only: absolute, nothing else moves) */
  .srch {
    position: absolute;
    z-index: 4;
    top: 0;
    right: 0;
    width: 12rem;
  }
  .srch:focus-within {
    width: 30rem;
  }
  /* ---------- hero ---------- */
  /* full width: out to main's 16 px padding (top, left, right); 60 % of the screen (style px: / zoom) */
  .thero {
    position: relative;
    z-index: 0;
    height: 25rem;
    height: calc(60vh / var(--tvzoom, 1));
    margin: -16px -16px 0;
    overflow: hidden;
  }
  .bg,
  .ly,
  .shade {
    position: absolute;
    top: 0;
    left: 0;
    right: 0;
    bottom: 0;
  }
  /* the no-backdrop look: a calm accent wash on the page colour (also under a backdrop that is still decoding) */
  .bg {
    background: #15181d;
    background: radial-gradient(ellipse at 78% 30%, color-mix(in srgb, var(--accent) 28%, var(--bg)) 0%, var(--bg) 68%);
  }
  /* each new picture fades in once over the old (opacity on one layer, no loop) */
  .ly {
    animation: tvh-in 0.4s ease-out both;
  }
  .bd {
    position: absolute;
    top: 0;
    left: 0;
    width: 100%;
    height: 100%;
    max-width: none;
    object-fit: cover;
    object-position: 50% 20%;
  }
  /* poster / logo on the right when there is no backdrop */
  .side {
    position: absolute;
    top: 12%;
    right: 8%;
    height: 68%;
    max-width: 30%;
    border-radius: 0.75rem;
    object-fit: cover;
    box-shadow: 0 1rem 2rem rgba(0, 0, 0, 0.45);
  }
  .side.lg {
    top: 18%;
    height: 44%;
    max-width: 26%;
    padding: 1.5rem;
    box-sizing: border-box;
    object-fit: contain;
    background: color-mix(in srgb, var(--surface) 80%, transparent);
    box-shadow: none;
  }
  /* fade into the page: dark left for the text, the page colour at the foot under the rows */
  .shade {
    background:
      linear-gradient(90deg, var(--bg) 0%, rgba(15, 17, 20, 0.75) 30%, transparent 62%),
      linear-gradient(0deg, var(--bg) 0%, transparent 50%);
    background:
      linear-gradient(90deg, var(--bg) 0%, color-mix(in srgb, var(--bg) 78%, transparent) 30%, transparent 62%),
      linear-gradient(0deg, var(--bg) 0%, color-mix(in srgb, var(--bg) 55%, transparent) 22%, transparent 50%);
  }
  .hx {
    position: absolute;
    left: var(--tvg);
    bottom: 4.75rem; /* above the first row's overlap */
    width: 36rem;
    max-width: 50%;
  }
  .ht {
    display: -webkit-box;
    -webkit-box-orient: vertical;
    -webkit-line-clamp: 2;
    overflow: hidden;
    margin: 0 0 0.35rem;
    font-size: 2.5rem;
    font-weight: 700;
    line-height: 1.1;
    letter-spacing: -0.01em;
    color: var(--text);
  }
  .meta {
    margin: 0 0 0.5rem;
    overflow: hidden;
    white-space: nowrap;
    text-overflow: ellipsis;
    font-size: 0.95rem;
    font-weight: 500;
    color: var(--text);
    opacity: 0.8;
  }
  .hp {
    width: 12rem;
    height: 4px;
    margin: 0 0 0.6rem;
    border-radius: 2px;
    overflow: hidden;
    background: rgba(255, 255, 255, 0.25);
  }
  .hp > div {
    height: 100%;
    background: var(--text);
    transform-origin: left;
  }
  .ov {
    display: -webkit-box;
    -webkit-box-orient: vertical;
    -webkit-line-clamp: 3;
    overflow: hidden;
    margin: 0 0 0.9rem;
    font-size: 0.95rem;
    line-height: 1.4;
    color: var(--text);
    opacity: 0.85;
  }
  .hbtns {
    display: flex;
    padding: 0.3rem 0; /* room for the focus scale (sideways: the gutter) */
  }
  .hbtn {
    flex: none;
    display: flex;
    align-items: center;
    margin-right: 0.85rem;
    padding: 0.6rem 1.35rem 0.6rem 1.05rem;
    border-radius: 0.6rem;
    font-size: 1rem;
    font-weight: 600;
    color: var(--text);
    background: rgba(255, 255, 255, 0.16);
    background: color-mix(in srgb, var(--text) 16%, transparent);
    text-decoration: none;
    white-space: nowrap;
  }
  .hbtn svg {
    width: 1.1rem;
    height: 1.1rem;
    margin-right: 0.5rem;
    fill: currentColor;
  }
  /* ---------- rows ---------- */
  /* the rows overlap the hero's foot (Apple TV) */
  .rows {
    position: relative;
    z-index: 1;
    display: block;
  }
  .hashero .rows {
    margin-top: -3.5rem;
  }
  .tvrow {
    margin: 0 0 0.5rem;
    content-visibility: auto;
    contain-intrinsic-size: auto 21rem;
  }
  .tvrow.wide {
    contain-intrinsic-size: auto 16rem;
  }
  /* the rows the focus is not in step back a little (instant, no fade: one paint per row move) */
  .rows:focus-within .tvrow:not(:focus-within) {
    opacity: 0.6;
  }
  .tvrow h2 {
    margin: 0;
    padding: 0 0 0 calc(var(--tvg) - 16px); /* main's content box starts 16px in */
    font-size: 1.45rem;
    font-weight: 700;
    line-height: 1.3;
    letter-spacing: -0.005em;
    color: var(--text);
  }
  /* room on every side for the 1.08 focus lift + its edge + shadow (nothing clips, nothing shifts): the box
     spans main's whole width (out over its 16 px padding to main's clip edge, never past it), the cards start
     on the gutter (padding), and the gutter is also the scroll padding (a browser scroll into view keeps it) */
  .sc {
    display: flex;
    overflow-x: auto;
    overflow-y: hidden;
    padding: 1rem var(--tvg);
    margin: 0 -16px;
    scroll-padding: 0 var(--tvg);
    scrollbar-width: none;
  }
  .sc::-webkit-scrollbar {
    display: none;
  }
  .card {
    flex: none;
    display: block;
    width: 9.5rem;
    margin-right: 1.4rem;
    color: inherit;
    text-decoration: none;
  }
  .wide .card {
    width: 17rem;
  }
  .art {
    position: relative;
    height: 14.25rem; /* 2:3 */
    border-radius: 0.75rem;
    overflow: hidden;
    background: var(--hover, #22262d);
  }
  .wide .art {
    height: 9.5625rem; /* 16:9 */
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
    font-size: 0.9rem;
    font-weight: 600;
    line-height: 1.3;
    color: var(--muted);
    overflow: hidden;
  }
  .pill {
    position: absolute;
    top: 0.5rem;
    left: 0.5rem;
    padding: 0.05rem 0.4rem;
    border-radius: 0.3rem;
    font-size: 0.65rem;
    font-weight: 700;
    letter-spacing: 0.04em;
    background: #d93a3a;
    color: #fff;
  }
  /* progress line inset at the art's foot (Apple TV) */
  .pbar {
    position: absolute;
    left: 0.75rem;
    right: 0.75rem;
    bottom: 0.6rem;
    height: 4px;
    border-radius: 2px;
    overflow: hidden;
    background: rgba(255, 255, 255, 0.3);
  }
  .pbar > div {
    height: 100%;
    background: #fff;
    transform-origin: left;
  }
  .txt {
    display: block;
    padding: 0.5rem 0.1rem 0;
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
    font-size: 0.9rem;
    font-weight: 600;
    color: var(--text);
  }
  .txt small {
    margin-top: 0.1rem;
    font-size: 0.78rem;
    color: var(--muted);
  }
  .empty {
    margin: 4rem 0 3rem;
    text-align: center;
    color: var(--muted);
  }
  .empty p {
    margin: 0 0 1rem;
    font-size: 1.05rem;
  }
  .empty a {
    display: inline-block;
    padding: 0.55rem 1.4rem;
    border-radius: 0.6rem;
    background: var(--hover, #22262d);
    color: var(--text);
    text-decoration: none;
    font-weight: 600;
  }
  /* loading: static blocks, hidden for the first 0.6 s (one opacity step, no loop) */
  .wait {
    opacity: 0;
    animation: tvh-in 0.3s ease 0.6s forwards;
  }
  .wh {
    display: block;
    height: 21rem;
    height: calc(60vh / var(--tvzoom, 1) - 3.5rem - 16px);
    margin: -16px -16px 0;
    background: var(--surface, #181b20);
  }
  .wt {
    display: block;
    width: 11rem;
    height: 1.3rem;
    margin: 1rem 0 1rem calc(var(--tvg) - 16px);
    border-radius: 0.3rem;
    background: var(--hover, #22262d);
  }
  .wr {
    display: flex;
    overflow: hidden;
    margin-left: calc(var(--tvg) - 16px);
  }
  .wr span {
    flex: none;
    width: 17rem;
    height: 9.5625rem;
    margin-right: 1.4rem;
    border-radius: 0.75rem;
    background: var(--surface, #181b20);
  }
  @keyframes tvh-in {
    from {
      opacity: 0;
    }
    to {
      opacity: 1;
    }
  }
  @media (prefers-reduced-motion: reduce) {
    .wait,
    .ly {
      animation: none;
      opacity: 1;
    }
  }
</style>
