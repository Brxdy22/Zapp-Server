<script>
  // Dashboard Catalog tab: billboard, what plays now, what was watched, watch time. Boxes in the shared
  // layout engine (L from Dashboard: drag, resize, add/remove, lock, saved per tab).
  // Polls /api/playback (server-cached, local tables only) only while mounted and the page is visible;
  // the popular list (changes slowly) is asked for on the first poll and then once a minute.
  import { V, play, playHash, lastEp, loadPlayed, resumeAt, clock as hms } from './vod.svelte.js';
  import BoxGrid from './BoxGrid.svelte';
  import Billboard from './Billboard.svelte';
  import Shelf from './Shelf.svelte';
  import Preview from './Preview.svelte';
  loadPlayed(); // series Resume on the billboard uses the played marks (AerioTV too)

  let { L } = $props();
  const POLL = 5000;
  const POP_EVERY = 60000;
  let d = $state(null);
  let err = $state('');
  let clock = $state(Date.now() / 1000); // 1 s tick for the hero progress between polls

  $effect(() => {
    let timer = null;
    let ctl = null;
    let dead = false;
    let skew = 0;
    let popAt = 0;
    const tick = async () => {
      timer = null;
      if (dead || document.hidden) return;
      ctl = new AbortController();
      try {
        const pop = !d?.popular || Date.now() - popAt > POP_EVERY;
        const r = await fetch(pop ? '/api/playback?pop=1' : '/api/playback', { signal: ctl.signal });
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        const j = await r.json();
        skew = j.now - Date.now() / 1000;
        if (j.popular) popAt = Date.now();
        else j.popular = d?.popular;
        d = j;
        clock = j.now;
        err = '';
      } catch (e) {
        if (e.name === 'AbortError') return;
        err = String(e.message || e);
      }
      if (!dead && !document.hidden) timer = setTimeout(tick, d && !d.ready ? 1500 : POLL);
    };
    const sec = setInterval(() => {
      if (!document.hidden && d?.playing.length) clock = Date.now() / 1000 + skew;
    }, 1000);
    const vis = () => {
      if (document.hidden) {
        clearTimeout(timer);
        timer = null;
        ctl?.abort();
      } else if (!timer) tick();
    };
    tick();
    document.addEventListener('visibilitychange', vis);
    return () => {
      dead = true;
      clearTimeout(timer);
      clearInterval(sec);
      ctl?.abort();
      document.removeEventListener('visibilitychange', vis);
    };
  });

  // ---------- formatting ----------
  const dur = (s) => {
    if (s == null) return '–';
    s = Math.max(0, Math.round(s));
    const h = Math.floor(s / 3600),
      m = Math.floor((s % 3600) / 60);
    return h ? `${h}h ${m}m` : m ? `${m}m` : `${s}s`;
  };
  const clockFmt = (s) => {
    s = Math.max(0, Math.round(s || 0));
    const h = Math.floor(s / 3600),
      m = Math.floor((s % 3600) / 60),
      x = s % 60;
    return `${h ? h + ':' + String(m).padStart(2, '0') : m}:${String(x).padStart(2, '0')}`;
  };
  const ago = (t) => {
    if (!t || !d) return '';
    const s = d.now - t;
    if (s < 3600) return `${Math.max(1, Math.round(s / 60))} min ago`;
    if (s < 86400) return `${Math.round(s / 3600)} h ago`;
    const n = Math.round(s / 86400);
    return n === 1 ? 'yesterday' : `${n} days ago`;
  };
  const num = (x) => (x == null ? '–' : x.toLocaleString());
  const chNum = (n) => (n == null ? '' : String(Number.isInteger(n) ? n : +n.toFixed(1)));
  const dayName = (iso, long) =>
    new Date(iso + 'T12:00:00').toLocaleDateString(undefined, long ? { weekday: 'long', month: 'short', day: 'numeric' } : { month: 'short', day: 'numeric' });
  const hide = (e) => (e.currentTarget.style.visibility = 'hidden');

  const href = (c) =>
    c.id == null
      ? null
      : c.kind === 'live'
        ? `#/live/${c.id}`
        : c.kind === 'movie'
          ? `#/vod/movie/${c.id}`
          : c.kind === 'series'
            ? `#/vod/series/${c.id}`
            : null;
  // now-playing row: this browser's own title opens its player, others open the title page
  const heroHref = (p) => {
    if (p.kind === 'live') return p.id != null ? `#/live/${p.id}` : null;
    if (V.id === p.id && V.kind === p.kind) return `#/vod/${p.kind}/${p.id}/play`;
    if (p.kind === 'movie') return `#/vod/movie/${p.id}`;
    return p.sid ? `#/vod/series/${p.sid}` : null;
  };
  const MODE = { transcode: 'Transcode', remux: 'Remux', direct: 'Direct play' };

  // ---------- derived ----------
  const playing = $derived(d?.playing || []);
  const hero = $derived(playing[0]);
  const more = $derived(playing.slice(1));
  const prog = (p) => {
    if (!p) return null;
    if (p.kind === 'live') {
      const g = p.programme;
      if (!g) return null;
      const a = Date.parse(g.start) / 1000,
        b = Date.parse(g.end) / 1000;
      if (!(b > a)) return null;
      return { f: Math.min(1, Math.max(0, (clock - a) / (b - a))), l: `${clockFmt(clock - a)} of ${clockFmt(b - a)}`, left: `${dur(b - clock)} left` };
    }
    if (p.pos != null && p.dur) {
      const pos = Math.min(p.dur, p.pos);
      return { f: pos / p.dur, l: `~${clockFmt(pos)} of ${clockFmt(p.dur)}`, left: `${dur(p.dur - pos)} left` };
    }
    return null;
  };
  const heroProg = $derived(prog(hero));

  const totals = $derived(d?.totals);
  const days = $derived(d?.days || []);
  const dayMax = $derived(Math.max(1, ...days.map((x) => x.secs)));
  // y ticks in whole hours (or 15 min steps for small values)
  const ticks = $derived.by(() => {
    const step = dayMax > 4 * 3600 ? Math.ceil(dayMax / 3 / 3600) * 3600 : dayMax > 3600 ? 3600 : 900;
    const out = [];
    for (let v = step; v <= dayMax; v += step) out.push(v);
    return out;
  });
  const yTop = $derived(Math.max(dayMax, ticks.at(-1) || 0));
  const heat = $derived(d?.heat || []);
  const heatMax = $derived(Math.max(1, ...heat.flat()));
  const WD = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
  const split = $derived.by(() => {
    const s = d?.split || {};
    const rows = [
      { k: 'live', l: 'Live TV', v: s.live || 0 },
      { k: 'movie', l: 'Movies', v: s.movie || 0 },
      { k: 'episode', l: 'Episodes', v: s.episode || 0 },
    ];
    const t = rows.reduce((a, r) => a + r.v, 0);
    return { rows, t };
  });
  const peak = $derived.by(() => {
    let best = null;
    heat.forEach((row, w) => row.forEach((v, h) => v > 0 && (!best || v > best.v) && (best = { w, h, v })));
    return best;
  });
  const hourLabel = (h) => new Date(2000, 0, 1, h).toLocaleTimeString(undefined, { hour: 'numeric' });

  // hover readouts (charts)
  let dayHover = $state(null);
  let heatHover = $state(null);

  const cat = $derived(d?.catalog || {});
  const pctOf = (a, b) => (b ? Math.round((100 * a) / b) : 0);
  const built = $derived(d?.index?.movies?.built_at);

  // ---------- billboard + continue / popular rows ----------
  const SLIDES_RES = 5;
  const SLIDES_MAX = 12;
  const kindName = (k) => (k === 'movie' ? 'Movie' : k === 'series' ? 'Series' : 'Episode');
  const resumeProg = (r) => ({ f: Math.min(1, r.pos / r.dur), left: `${dur(r.dur - r.pos)} left` });
  const resumeOf = (r) => (r.kind === 'episode' ? { kind: 'episode', id: r.id } : { kind: 'movie', id: r.id });
  // "Resume S3E18 12:05" / "Resume 41:20" (episode code from the row's "S3E18 · Title" label)
  const resumeLabel = (r) => {
    const code = r.kind === 'episode' ? /^S\d+E\d+$/.exec((r.sub || '').split(' · ')[0])?.[0] : '';
    return `Resume ${code ? code + ' ' : ''}${hms(r.pos)}`;
  };
  const fromStart = (kind, id) => ({ label: 'Play from start', kind, id, start: true, href: playHash(kind, id) });
  const infoOf = (c) =>
    c.kind === 'movie' ? `#/vod/movie/${c.id}` : c.kind === 'series' ? `#/vod/series/${c.id}` : c.sid ? `#/vod/series/${c.sid}` : null;
  // billboard meta line: Movie • Drama • Comedy • 2024 • ★ 7.4
  const metaOf = (c) =>
    [kindName(c.kind === 'episode' ? 'series' : c.kind), ...(c.genres || []).slice(0, 2), c.year, c.rating ? `★ ${c.rating}` : ''].filter(Boolean);
  // tile-size backdrop (512 px, disk-cached) instead of the 1280 px billboard file
  const thumbOf = (u) => (u ? u.replace('/api/vod/image/backdrop/', '/api/vod/image/card/') : null);
  const resume = $derived(d?.resume || []);
  const popular = $derived(d?.popular || []);
  // Top 10: first 10 popular titles; the Map feeds the small TOP 10 badge on every row
  const top10 = $derived(popular.slice(0, 10));
  let topPrev = new Map(),
    topSig = '';
  const top = $derived.by(() => {
    const sig = top10.map((c) => `${c.kind}:${c.id}`).join(',');
    if (sig === topSig) return topPrev;
    topSig = sig;
    return (topPrev = new Map(top10.map((c, k) => [`${c.kind}:${c.id}`, k + 1])));
  });
  const tileOf = (c) => ({
    key: `${c.kind}:${c.id}`,
    kind: c.kind,
    id: c.id,
    name: c.name,
    year: c.year,
    rating: c.rating,
    genres: c.genres,
    tag: c.tag,
    poster: c.poster,
    backdrop: thumbOf(c.backdrop),
    href: infoOf(c),
  });
  const topTiles = $derived(top10.map(tileOf));
  // same list on a poll with unchanged data -> same array, so the billboard keeps its slide and timer
  let slidesPrev = [],
    slidesSig = '';
  const slides = $derived.by(() => {
    const out = [];
    const seen = new Set();
    for (const r of resume.slice(0, SLIDES_RES)) {
      const t = r.kind === 'episode' ? `series:${r.sid ?? 'e' + r.id}` : `movie:${r.id}`;
      seen.add(t);
      out.push({
        key: `r:${r.kind}:${r.id}`,
        eyebrow: `Continue watching · ${kindName(r.kind === 'episode' ? 'series' : 'movie')}`,
        name: r.name || 'Untitled',
        sub: r.kind === 'episode' ? r.sub : '',
        meta: metaOf(r),
        overview: r.overview,
        backdrop: r.backdrop,
        poster: r.poster,
        prog: resumeProg(r),
        chips: ['Continue watching'],
        primary: { label: resumeLabel(r), ...resumeOf(r), href: playHash(r.kind, r.id) },
        alt: fromStart(r.kind, r.id),
        info: infoOf(r),
      });
    }
    // popular: titles with a backdrop first (they make the better billboard), order kept otherwise
    const pop = popular.filter((c) => !seen.has(`${c.kind}:${c.id}`));
    for (const c of [...pop.filter((c) => c.backdrop), ...pop.filter((c) => !c.backdrop)]) {
      if (out.length >= SLIDES_MAX) break;
      let primary,
        alt = null;
      if (c.kind === 'movie') {
        const at = resumeAt('movie', c.id);
        primary = { label: at ? `Resume ${hms(at)}` : 'Play', kind: 'movie', id: c.id, href: playHash('movie', c.id) };
        if (at) alt = fromStart('movie', c.id);
      } else {
        const le = lastEp(c.id);
        const at = le?.e && !le.done ? resumeAt('episode', le.e) : 0;
        primary = le?.e && !le.done
          ? { label: at ? `Resume ${hms(at)}` : 'Resume', kind: 'episode', id: le.e, href: playHash('episode', le.e) }
          : { label: 'Episodes', href: `#/vod/series/${c.id}` };
        if (at) alt = fromStart('episode', le.e);
      }
      out.push({
        key: `p:${c.kind}:${c.id}`,
        eyebrow: `Popular · ${kindName(c.kind)}`,
        name: c.name,
        meta: metaOf(c),
        overview: c.overview,
        backdrop: c.backdrop,
        poster: c.poster,
        prog: null,
        chips: [c.tag, top.has(`${c.kind}:${c.id}`) ? `#${top.get(`${c.kind}:${c.id}`)} in Top 10` : ''].filter(Boolean),
        primary,
        alt,
        info: infoOf(c),
      });
    }
    const sig = JSON.stringify(out);
    if (sig === slidesSig) return slidesPrev;
    slidesSig = sig;
    return (slidesPrev = out);
  });
  // Continue watching: in progress first (with progress), then recently watched titles not in that list
  const cont = $derived.by(() => {
    const seen = new Set(resume.map((r) => (r.kind === 'episode' ? `series:${r.sid}` : `movie:${r.id}`)));
    const rest = (d?.recent_titles || []).filter((c) => !seen.has(`${c.kind}:${c.id}`));
    return [...resume.map((r) => ({ ...r, res: true })), ...rest];
  });
  // Continue rows (Shelf static mode): in progress opens the player, recently watched the title page
  const resTile = (r) => ({
    key: `r:${r.kind}:${r.id}`,
    kind: r.kind,
    id: r.id,
    name: r.name,
    sub: r.kind === 'episode' ? (r.sub || '').split(' · ')[0] : '',
    year: r.year,
    genres: r.genres,
    href: playHash(r.kind, r.id),
    onclick: (e) => onPlay(e, r.kind, r.id),
    play: () => play(r.kind, r.id),
    info: infoOf(r),
    poster: r.poster,
    backdrop: thumbOf(r.backdrop),
    prog: r.dur ? Math.min(1, Math.max(0, r.pos / r.dur)) : null,
    meta: [r.kind === 'episode' && r.sub ? r.sub : '', r.dur ? `${dur(r.dur - r.pos)} left` : ''].filter(Boolean).join(' · ') || 'Movie',
  });
  const contTiles = $derived(
    cont.map((c) =>
      c.res
        ? resTile(c)
        : {
            key: `w:${c.kind}:${c.id ?? c.name}`,
            kind: c.kind,
            id: c.id,
            name: c.name,
            year: c.year,
            href: href(c) || undefined,
            info: href(c) || undefined,
            poster: c.poster,
            backdrop: thumbOf(c.backdrop),
            meta: [c.kind === 'series' && c.sub ? c.sub : '', ago(c.last)].filter(Boolean).join(' · '),
          },
    ),
  );
  const contSmall = $derived(resume.map(resTile));
  let becN = $state([null, null, null]); // tiles per "because" row, null until loaded
  const onPlay = (e, kind, id) => {
    if (e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey) return;
    e.preventDefault();
    play(kind, id);
  };

  // chart geometry (viewBox units; the SVG scales to its box)
  const CW = 600,
    CH = 150,
    PL = 34,
    PB = 18,
    PT = 6;
  const bw = $derived((CW - PL) / Math.max(1, days.length));
  const by = (v) => CH - PB - ((CH - PB - PT) * v) / yTop;
  const barPath = (i, v) => {
    const x = PL + i * bw + 1,
      w = Math.max(1, bw - 2),
      y = by(v),
      b = CH - PB,
      r = Math.min(4, w / 2, b - y);
    if (v <= 0 || b - y < 0.5) return '';
    return `M${x},${b}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${b}Z`;
  };
</script>

{#snippet poster(src, label)}
  <div class="art">
    <span class="ph" aria-hidden="true">{(label || '?').slice(0, 1)}</span>
    {#if src}<img {src} alt="" loading="lazy" decoding="async" onerror={hide} />{/if}
  </div>
{/snippet}

{#snippet logo(src, label)}
  <div class="logo">
    <span class="ph" aria-hidden="true">{(label || '?').slice(0, 2)}</span>
    {#if src}<img {src} alt="" loading="lazy" decoding="async" onerror={hide} />{/if}
  </div>
{/snippet}

{#snippet link(h, cls, body, arg)}
  {#if h}<a class={cls} href={h}>{@render body(arg)}</a>{:else}<div class={cls}>{@render body(arg)}</div>{/if}
{/snippet}

<div class="cat">
  <Preview />
  {#if err && !d}<p class="muted">Playback stats unavailable: {err}</p>{/if}
  {#if !d}
    {#if !err}<div class="skel" aria-busy="true"></div>{/if}
  {:else}
    <BoxGrid {L} body={box} />
  {/if}
</div>

{#snippet box(id)}
  {#if id === 'hero'}
    {#if slides.length}
      <Billboard {slides} />
    {:else}
      <p class="pad muted">{d.index?.movies?.built_at ? 'Popular titles show up here once the TMDB fill has run.' : 'The library index is still building.'}</p>
    {/if}
  {:else if id === 'nowplaying'}
    {#if hero}
      <div class="hero" role="group" aria-label="Now playing">
        {#if hero.backdrop}<img class="bd" src={hero.backdrop} alt="" decoding="async" onerror={hide} />{/if}
        <div class="shade"></div>
        <div class="hin">
          {#if hero.kind === 'live'}
            <div class="hlogo">{@render logo(hero.logo, hero.name)}</div>
          {:else}
            <div class="hposter">{@render poster(hero.poster, hero.series || hero.name)}</div>
          {/if}
          <div class="htext">
            <div class="eyebrow">
              <span class="pulse" aria-hidden="true"></span>Now playing · {hero.kind === 'live' ? 'Live TV' : hero.kind === 'movie' ? 'Movie' : 'Episode'}
            </div>
            <p class="htitle">
              {#if hero.kind === 'live' && hero.number != null}<span class="chn">{chNum(hero.number)}</span>{/if}
              {hero.kind === 'episode' ? hero.series : hero.name}
            </p>
            {#if hero.kind === 'episode' && hero.sub}<p class="hsub">{hero.sub}</p>{/if}
            {#if hero.kind === 'live' && hero.programme}<p class="hsub">{hero.programme.title}</p>{/if}
            {#if hero.kind === 'movie' && hero.year}<p class="hsub">{hero.year}</p>{/if}
            {#if heroProg}
              <div class="hprog" role="progressbar" aria-label="Progress" aria-valuemin="0" aria-valuemax="100" aria-valuenow={Math.round(heroProg.f * 100)}>
                <div style:width={`${heroProg.f * 100}%`}></div>
              </div>
              <div class="hpl"><span>{heroProg.l}</span><span>{heroProg.left}</span></div>
            {/if}
            <div class="chips">
              <span class="chip">Zapp</span>
              {#if hero.kind !== 'live'}<span class="chip">{MODE[hero.mode] || hero.mode}</span>{/if}
              {#if hero.kind === 'live' && hero.viewers > 1}<span class="chip">{hero.viewers} viewers</span>{/if}
              {#if hero.kind === 'live' && !hero.ready}<span class="chip">Starting…</span>{/if}
              {#if hero.fail}<span class="chip bad">{hero.fail}</span>{/if}
              <span class="chip ghost">for {dur(clock - hero.since)}</span>
            </div>
            {#if heroHref(hero)}<a class="cta" href={heroHref(hero)}>{hero.kind === 'live' ? 'Open channel' : V.id === hero.id && V.kind === hero.kind ? 'Open player' : 'Open title'}</a>{/if}
          </div>
        </div>
      </div>
      {#if more.length}
        <div class="also">
          {#each more as p (p.kind + p.id)}
            {@render link(heroHref(p), 'mini', miniBody, p)}
          {/each}
        </div>
      {/if}
    {:else}
      <p class="pad idle"><span class="muted">Nothing playing right now.</span> <a href="#/live">Live TV</a> · <a href="#/movies">Movies</a> · <a href="#/series">Series</a></p>
    {/if}
  {:else if id === 'tiles'}
    {#if totals}
      <div class="tiles">
        {#each [['Today', totals.today], ['This week', totals.week], ['30 days', totals.month], ['All time', totals.all]] as [l, t] (l)}
          <div class="tile">
            <span class="tl">{l}</span>
            <b>{dur(t.secs)}</b>
            <span class="ts">{num(t.plays)} play{t.plays === 1 ? '' : 's'}</span>
          </div>
        {/each}
        <div class="tile">
          <span class="tl">Streak</span>
          <b>{d.streak?.current || 0} day{d.streak?.current === 1 ? '' : 's'}</b>
          <span class="ts">best {d.streak?.best || 0}</span>
        </div>
        <div class="tile">
          <span class="tl">Busiest day</span>
          <b>{d.best_day ? dur(d.best_day.secs) : '–'}</b>
          <span class="ts">{d.best_day ? dayName(d.best_day.d) : 'no plays yet'}</span>
        </div>
      </div>
    {:else}{@render wait()}{/if}
  {:else if id === 'continue'}
    {#if contTiles.length}<Shelf items={contTiles} {top} />{:else}{@render none('Nothing watched yet.')}{/if}
  {:else if id === 'later'}
    <Shelf id="later" {top} empty="Nothing saved yet. Use + Watch later on a title page." />
  {:else if id === 'continue-compact'}
    {#if contSmall.length}<Shelf items={contSmall} compact {top} />{:else}<p class="muted small shelf-void">Nothing in progress.</p>{/if}
  {:else if id === 'because'}
    {#each [0, 1, 2] as s (s)}
      <Shelf id="because" seed={s} {top} hideEmpty oncount={(n) => (becN[s] = n)} />
    {/each}
    {#if becN.every((n) => n === 0)}<p class="muted small shelf-void">Watch a movie or series to get picks here.</p>{/if}
  {:else if id === 'new' || id === 'added' || id.startsWith('g:')}
    <Shelf {id} {top} />
  {:else if id === 'popular'}
    {#if topTiles.length}
      <Shelf items={topTiles} rank />
    {:else}{@render none(d.popular ? 'No popularity data yet (TMDB fill).' : 'Loading…')}{/if}
  {:else if id === 'recent-channels'}
    {#if d.recent_channels?.length}
      <div class="scroller">
        {#each d.recent_channels as c (c.id ?? c.name)}
          {@render link(href(c), 'ccard', ccardBody, c)}
        {/each}
      </div>
    {:else}{@render none('No live channels watched yet.')}{/if}
  {:else if id === 'top-titles'}
    {#if d.top_titles?.length}
      <ol class="rank">
        {#each d.top_titles as c, i (c.kind + (c.id ?? c.name))}
          <li>{@render link(href(c), 'ritem', rankBody, { c, i, isCh: false })}</li>
        {/each}
      </ol>
    {:else}{@render none('No titles watched in the last 30 days.')}{/if}
  {:else if id === 'top-channels'}
    {#if d.top_channels?.length}
      <ol class="rank">
        {#each d.top_channels as c, i (c.id ?? c.name)}
          <li>{@render link(href(c), 'ritem', rankBody, { c, i, isCh: true })}</li>
        {/each}
      </ol>
    {:else}{@render none('No channels watched in the last 30 days.')}{/if}
  {:else if id === 'charts'}
    {#if d.ready}
      <p class="readout" aria-live="polite">
        {#if dayHover != null}<b>{dur(days[dayHover].secs)}</b> {dayName(days[dayHover].d, true)}{:else}<b>{dur(totals?.month.secs)}</b> in total{/if}
      </p>
      <svg viewBox={`0 0 ${CW} ${CH}`} role="img" aria-label={`Watch time per day, last ${days.length} days, peak ${dur(dayMax)}`} onpointerleave={() => (dayHover = null)}>
        {#each ticks as t (t)}
          <line class="gl" x1={PL} x2={CW} y1={by(t)} y2={by(t)} />
          <text class="ax" x={PL - 6} y={by(t) + 3} text-anchor="end">{t >= 3600 ? `${t / 3600}h` : `${t / 60}m`}</text>
        {/each}
        <line class="base" x1={PL} x2={CW} y1={CH - PB} y2={CH - PB} />
        {#each days as x, i (x.d)}
          <path class="bar" class:hl={dayHover === i} d={barPath(i, x.secs)} />
          {#if i % 7 === (days.length - 1) % 7}
            <text class="ax" x={PL + i * bw + bw / 2} y={CH - 4} text-anchor="middle">{i === days.length - 1 ? 'Today' : dayName(x.d)}</text>
          {/if}
          <rect class="hit" x={PL + i * bw} y={PT} width={bw} height={CH - PB - PT} onpointerenter={() => (dayHover = i)} role="presentation" />
        {/each}
      </svg>
      <details>
        <summary>Show as table</summary>
        <table>
          <thead><tr><th>Day</th><th>Watch time</th></tr></thead>
          <tbody>
            {#each days.slice().reverse() as x (x.d)}<tr><td>{dayName(x.d, true)}</td><td>{dur(x.secs)}</td></tr>{/each}
          </tbody>
        </table>
      </details>
    {:else}{@render wait()}{/if}
  {:else if id === 'heatmap'}
    {#if d.ready}
      <p class="readout" aria-live="polite">
        {#if heatHover}<b>{dur(heat[heatHover.w][heatHover.h])}</b> {WD[heatHover.w]} {hourLabel(heatHover.h)}{:else if peak}Most often <b>{WD[peak.w]} {hourLabel(peak.h)}</b>{:else}No plays yet{/if}
      </p>
      <svg class="heat" viewBox="0 0 296 110" role="img" aria-label={peak ? `Watch time by weekday and hour, peak ${WD[peak.w]} ${hourLabel(peak.h)}` : 'Watch time by weekday and hour'} onpointerleave={() => (heatHover = null)}>
        {#each heat as row, w (w)}
          <text class="ax" x="22" y={w * 13 + 10} text-anchor="end">{WD[w]}</text>
          {#each row as v, h (h)}
            <rect
              class="cell"
              class:hl={heatHover?.w === w && heatHover?.h === h}
              x={26 + h * 11 + 1}
              y={w * 13 + 1}
              width="9"
              height="11"
              rx="2"
              style:fill-opacity={v > 0 ? 0.18 + 0.82 * Math.sqrt(v / heatMax) : null}
              class:empty={v <= 0}
              onpointerenter={() => (heatHover = { w, h })}
              role="presentation"
            />
          {/each}
        {/each}
        {#each [0, 6, 12, 18] as h (h)}
          <text class="ax" x={26 + h * 11 + 1} y="104">{hourLabel(h)}</text>
        {/each}
      </svg>
    {:else}{@render wait()}{/if}
  {:else if id === 'split'}
    {#if d.ready}
      <ul class="split">
        {#each split.rows as r (r.k)}
          <li>
            <div class="sl"><span>{r.l}</span><span class="muted">{dur(r.v)} · {pctOf(r.v, split.t)}%</span></div>
            <div class="sbar"><div style:width={`${pctOf(r.v, split.t)}%`}></div></div>
          </li>
        {/each}
      </ul>
    {:else}{@render wait()}{/if}
  {:else if id === 'library'}
    <div class="strip" aria-label="Library">
      <span><b>{num(cat.channels)}</b> channels</span>
      <span><b>{num(cat.movies?.count)}</b> movies{#if cat.movies?.count}<i> · {pctOf(cat.movies.tmdb, cat.movies.count)}% TMDB</i>{/if}</span>
      <span><b>{num(cat.series?.count)}</b> series{#if cat.series?.count}<i> · {pctOf(cat.series.tmdb, cat.series.count)}% TMDB</i>{/if}</span>
      {#if built}<span class="muted">index {ago(built)}</span>{/if}
      {#if err}<span class="bad">Update failed: {err}</span>{/if}
    </div>
  {/if}
{/snippet}

{#snippet wait()}<p class="muted small">Loading…</p>{/snippet}
{#snippet none(t)}<p class="muted small">{t}</p>{/snippet}

{#snippet miniBody(p)}
  {#if p.kind === 'live'}{@render logo(p.logo, p.name)}{:else}{@render poster(p.poster, p.series || p.name)}{/if}
  <span class="mt"><b>{p.kind === 'episode' ? p.series : p.name}</b><small>{p.kind === 'episode' ? p.sub : p.kind === 'live' ? p.programme?.title || 'Live TV' : 'Movie'} · {dur(clock - p.since)}</small></span>
{/snippet}

{#snippet ccardBody(c)}
  {@render logo(c.logo, c.name)}
  <span class="pn">{#if c.number != null}<span class="chn">{chNum(c.number)}</span>{/if}{c.name}</span>
  <span class="pm">{ago(c.last)}</span>
{/snippet}

{#snippet rankBody({ c, i, isCh })}
  <span class="rn" aria-hidden="true">{i + 1}</span>
  {#if isCh}{@render logo(c.logo, c.name)}{:else}{@render poster(c.poster, c.name)}{/if}
  <span class="rt"><b>{c.name}</b><small>{dur(c.secs)} · {c.plays} play{c.plays === 1 ? '' : 's'}{c.kind === 'series' ? ' · series' : ''}</small></span>
{/snippet}

<style>
  .cat {
    max-width: 1500px;
  }
  .skel {
    height: 300px;
    border-radius: var(--radius);
    background: linear-gradient(90deg, var(--surface), var(--hover), var(--surface));
  }
  .small {
    font-size: 13px;
  }
  .pad {
    margin: 0;
    padding: 4px 14px 14px;
  }
  .idle a {
    color: var(--accent);
  }
  .muted {
    color: var(--muted);
  }
  .bad {
    color: #ff7a7a;
  }

  /* ---------- hero ---------- */
  .hero {
    position: relative;
    overflow: hidden;
    background: var(--surface);
    min-height: 220px;
    contain: layout paint;
  }
  .bd {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    max-width: none;
    object-fit: cover;
    object-position: center 25%;
  }
  .shade {
    position: absolute;
    inset: 0;
    background:
      linear-gradient(90deg, var(--surface) 0%, color-mix(in srgb, var(--surface) 82%, transparent) 38%, color-mix(in srgb, var(--surface) 30%, transparent) 75%, transparent 100%),
      linear-gradient(0deg, var(--surface) 0%, transparent 45%);
  }
  .hin {
    position: relative;
    display: flex;
    gap: 22px;
    align-items: flex-end;
    padding: 24px;
    min-height: inherit;
    box-sizing: border-box;
  }
  .hposter {
    width: 150px;
    flex: none;
  }
  .hlogo {
    width: 180px;
    flex: none;
  }
  .htext {
    min-width: 0;
    flex: 1 1 auto;
    max-width: 640px;
  }
  .eyebrow {
    display: flex;
    align-items: center;
    gap: 8px;
    font-size: 12px;
    font-weight: 600;
    letter-spacing: 0.06em;
    text-transform: uppercase;
    color: var(--muted);
  }
  .pulse {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: var(--accent);
    box-shadow: 0 0 0 0 var(--accent-soft);
    animation: pulse 2s ease-out infinite;
  }
  @keyframes pulse {
    70% {
      box-shadow: 0 0 0 8px transparent;
    }
  }
  @media (prefers-reduced-motion: reduce) {
    .pulse {
      animation: none;
    }
  }
  .htitle {
    font-weight: 700;
    margin: 6px 0 4px;
    font-size: clamp(22px, 3.4vw, 36px);
    line-height: 1.12;
    overflow-wrap: anywhere;
  }
  .hsub {
    margin: 0 0 8px;
    color: var(--muted);
    font-size: 15px;
  }
  .chn {
    font-variant-numeric: tabular-nums;
    color: var(--muted);
    font-weight: 500;
    margin-right: 0.4em;
  }
  .hprog {
    height: 4px;
    border-radius: 2px;
    background: color-mix(in srgb, var(--text) 18%, transparent);
    overflow: hidden;
    margin-top: 12px;
  }
  .hprog > div {
    height: 100%;
    background: var(--accent);
    border-radius: 2px;
    transition: width 1s linear;
  }
  .hpl {
    display: flex;
    justify-content: space-between;
    font-size: 12px;
    color: var(--muted);
    margin-top: 5px;
    font-variant-numeric: tabular-nums;
  }
  .chips {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    margin-top: 12px;
  }
  .chip {
    font-size: 12px;
    padding: 2px 9px;
    border-radius: 999px;
    background: var(--accent-soft);
    color: var(--text);
  }
  .chip.ghost {
    background: color-mix(in srgb, var(--text) 9%, transparent);
    color: var(--muted);
  }
  .cta {
    display: inline-block;
    margin-top: 16px;
    padding: 8px 18px;
    border-radius: 8px;
    background: var(--accent);
    color: var(--on-accent);
    font-weight: 650;
    text-decoration: none;
  }
  .cta:hover {
    filter: brightness(1.08);
  }
  .also {
    display: flex;
    flex-wrap: wrap;
    gap: 10px;
    padding: 0 14px 14px;
  }
  .mini {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 8px 12px 8px 8px;
    border-radius: 10px;
    background: var(--surface);
    border: 1px solid var(--border);
    color: inherit;
    text-decoration: none;
    max-width: 100%;
  }
  .mini :global(.art) {
    width: 36px;
  }
  .mini :global(.logo) {
    width: 64px;
  }
  .mt {
    display: flex;
    flex-direction: column;
    min-width: 0;
  }
  .mt b,
  .mt small {
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .mt small {
    color: var(--muted);
  }

  /* ---------- artwork boxes: fixed aspect, so no layout shift ---------- */
  .art,
  .logo {
    position: relative;
    border-radius: 8px;
    overflow: hidden;
    background: var(--hover);
    flex: none;
  }
  .art {
    aspect-ratio: 2 / 3;
  }
  .logo {
    aspect-ratio: 16 / 9;
    background: var(--panel, var(--hover));
  }
  .art img,
  .logo img {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    object-fit: cover;
  }
  .logo img {
    object-fit: contain;
    padding: 12%;
    box-sizing: border-box;
  }
  .ph {
    position: absolute;
    inset: 0;
    display: grid;
    place-items: center;
    font-size: 26px;
    font-weight: 700;
    color: var(--muted);
    opacity: 0.5;
    text-transform: uppercase;
  }
  .logo .ph {
    font-size: 18px;
  }

  /* ---------- tiles ---------- */
  .tiles {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(140px, 1fr));
    gap: 10px;
  }
  .tile {
    display: flex;
    flex-direction: column;
    gap: 2px;
    padding: 12px 14px;
    background: var(--panel, var(--hover));
    border: 1px solid var(--border);
    border-radius: var(--radius);
  }
  .tile b {
    font-size: 22px;
    font-variant-numeric: tabular-nums;
  }
  .tl,
  .ts {
    font-size: 12px;
    color: var(--muted);
  }

  /* ---------- poster / channel rows ---------- */
  .scroller {
    display: flex;
    gap: 14px;
    overflow-x: auto;
    overscroll-behavior-x: contain;
    scroll-snap-type: x proximity;
    padding: 2px 2px 10px;
    scrollbar-width: thin;
  }
  .ccard {
    flex: none;
    display: flex;
    flex-direction: column;
    gap: 3px;
    color: inherit;
    text-decoration: none;
    scroll-snap-align: start;
  }
  .ccard {
    width: 180px;
  }
  .ccard :global(.logo) {
    margin-bottom: 5px;
    transition: transform 0.15s ease, box-shadow 0.15s ease;
  }
  a.ccard:hover :global(.logo),
  a.ccard:focus-visible :global(.logo) {
    transform: translateY(-3px);
    box-shadow: 0 0 0 2px var(--accent);
  }
  .pn {
    font-size: 13px;
    font-weight: 600;
    line-height: 1.25;
    display: -webkit-box;
    -webkit-line-clamp: 2;
    line-clamp: 2;
    -webkit-box-orient: vertical;
    overflow: hidden;
  }
  .pm {
    font-size: 12px;
    color: var(--muted);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }

  /* ---------- rankings ---------- */
  .rank {
    list-style: none;
    margin: 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    gap: 6px;
  }
  .ritem {
    display: flex;
    align-items: center;
    gap: 12px;
    padding: 6px 10px 6px 4px;
    border-radius: 10px;
    color: inherit;
    text-decoration: none;
  }
  a.ritem:hover,
  a.ritem:focus-visible {
    background: var(--hover);
  }
  .rn {
    width: 34px;
    flex: none;
    text-align: right;
    font-size: 30px;
    font-weight: 800;
    line-height: 1;
    font-variant-numeric: tabular-nums;
    color: var(--muted);
    opacity: 0.55;
  }
  .ritem :global(.art) {
    width: 40px;
    border-radius: 5px;
  }
  .ritem :global(.logo) {
    width: 72px;
    border-radius: 5px;
  }
  .ritem :global(.ph) {
    font-size: 14px;
  }
  .rt {
    display: flex;
    flex-direction: column;
    min-width: 0;
  }
  .rt b {
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    font-weight: 600;
  }
  .rt small {
    color: var(--muted);
    font-variant-numeric: tabular-nums;
  }

  /* ---------- charts ---------- */
  .readout {
    margin: 0 0 8px;
    font-size: 13px;
    color: var(--muted);
    min-height: 1.3em;
    font-variant-numeric: tabular-nums;
  }
  .readout b {
    color: var(--text);
  }
  svg {
    display: block;
    width: 100%;
    height: auto;
    overflow: visible;
  }
  svg.heat {
    max-width: 720px;
  }
  .gl {
    stroke: var(--divider, var(--border));
    stroke-width: 1;
  }
  .base {
    stroke: var(--border);
    stroke-width: 1;
  }
  .ax {
    font-size: 9px;
    fill: var(--muted);
  }
  .bar {
    fill: var(--accent);
    opacity: 0.85;
  }
  .bar.hl {
    opacity: 1;
  }
  .hit {
    fill: transparent;
  }
  .hit:hover {
    fill: color-mix(in srgb, var(--text) 6%, transparent);
  }
  .cell {
    fill: var(--accent);
  }
  .cell.empty {
    fill: var(--hover);
  }
  .cell.hl {
    stroke: var(--text);
    stroke-width: 1.5;
  }
  details {
    margin-top: 6px;
    font-size: 12px;
    color: var(--muted);
  }
  summary {
    cursor: pointer;
  }
  table {
    border-collapse: collapse;
    margin-top: 6px;
    font-variant-numeric: tabular-nums;
  }
  td,
  th {
    text-align: left;
    padding: 2px 16px 2px 0;
  }
  .split {
    list-style: none;
    margin: 10px 0 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    gap: 14px;
  }
  .sl {
    display: flex;
    justify-content: space-between;
    gap: 8px;
    font-size: 13px;
    margin-bottom: 5px;
  }
  .sbar {
    height: 8px;
    border-radius: 4px;
    background: var(--hover);
    overflow: hidden;
  }
  .sbar > div {
    height: 100%;
    background: var(--accent);
    border-radius: 4px;
  }

  /* ---------- library strip ---------- */
  .strip {
    display: flex;
    flex-wrap: wrap;
    gap: 6px 22px;
    font-size: 13px;
    color: var(--muted);
  }
  .strip b {
    color: var(--text);
    font-variant-numeric: tabular-nums;
  }
  .strip i {
    font-style: normal;
  }

  @media (max-width: 560px) {
    .hin {
      padding: 16px;
      gap: 14px;
    }
    .hposter {
      width: 92px;
    }
    .hlogo {
      width: 110px;
    }
    .ccard {
      width: 150px;
    }
  }
</style>
