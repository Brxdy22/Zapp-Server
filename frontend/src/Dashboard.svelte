<script>
  // Dashboard page with two tabs: Catalog (default, #/dashboard; lazy DashCatalog chunk with its own poll)
  // and Server (#/dashboard/server; the box system). Server polls /api/stats only while its tab is shown
  // and the page is visible.
  let { tab = 'catalog' } = $props();
  const TABS = [
    { id: 'catalog', label: 'Catalog', href: '#/dashboard' },
    { id: 'server', label: 'Server', href: '#/dashboard/server' },
  ];
  const POLL = 3000;
  let s = $state(null);
  let err = $state('');

  $effect(() => {
    if (tab !== 'server') return;
    let timer = null;
    let ctl = null;
    let dead = false;
    const tick = async () => {
      timer = null;
      if (dead || document.hidden) return;
      ctl = new AbortController();
      try {
        const r = await fetch('/api/stats', { signal: ctl.signal });
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        s = await r.json();
        err = '';
      } catch (e) {
        if (e.name === 'AbortError') return;
        err = String(e.message || e);
      }
      if (!dead && !document.hidden) timer = setTimeout(tick, POLL);
    };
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
      ctl?.abort();
      document.removeEventListener('visibilitychange', vis);
    };
  });

  const GB = 1024 ** 3;
  const bytes = (n) =>
    n == null ? '–' : n >= GB ? `${(n / GB).toFixed(1)} GB` : `${Math.round(n / 1024 ** 2)} MB`;
  const dur = (sec) => {
    if (sec == null) return '–';
    sec = Math.max(0, Math.round(sec));
    const h = Math.floor(sec / 3600),
      m = Math.floor((sec % 3600) / 60);
    return h ? `${h}h ${m}m` : m ? `${m}m` : `${sec}s`;
  };
  const since = (t) => (s && t ? dur(s.now - t) : '–');
  const ago = (t) => (s && t ? `${dur(s.now - t)} ago` : 'never');
  const pct = (a, b) => (b ? Math.min(100, Math.round((100 * a) / b)) : 0);
  const n = (x) => (x == null ? '–' : x.toLocaleString());
  const href = (p) =>
    p.kind === 'live' ? `#/live/${p.id}` : p.kind === 'movie' ? `#/vod/movie/${p.id}` : null;

  const sys = $derived(s?.system || {});
  const dc = $derived(s?.dispatcharr);
  const usage = $derived(s?.usage);
  // Combined view: Dispatcharr's lists (every app) joined with Zapp's own jobs server-side.
  const st = $derived(s?.streams || { source: 'zapp', live: s?.playing.live || [], vod: s?.playing.vod || [] });
  const nowPlaying = $derived(s ? st.live.length + st.vod.length : 0);
  // Short client label from a user agent: "SomeApp/1.2 (Android ...)" -> "SomeApp"
  const app = (c) => (c.zapp ? 'Zapp' : (c.ua || '').split(/[\s/(]/)[0] || 'client');

  // Box catalogue. The first four are the original panels and the default view; the rest can be added.
  // small: lower default height and narrower flex basis.
  const BOXES = {
    live: { title: 'Live status', desc: 'What plays now plus provider connections' },
    health: { title: 'Server health', desc: 'CPU, RAM, disk, GPU and index state' },
    usage: { title: 'Usage', desc: 'Watch time, top channels and titles, recent plays' },
    catalog: { title: 'Catalog', desc: 'Library counts and TMDB match rates' },
    playing: { title: 'Now playing', desc: 'Live channels and VOD playing in Dispatcharr, Zapp marked' },
    providers: { title: 'Provider connections', desc: 'Used and free slots per provider' },
    cpuram: { title: 'CPU and RAM', desc: 'Host CPU and memory, Zapp share, load', small: true },
    gpu: { title: 'GPU', desc: 'Utilisation, encoder, decoder, memory, temperature', small: true },
    disk: { title: 'Segment disk', desc: 'Space used by the segment tmp folder', small: true },
    index: { title: 'Index and TMDB fill', desc: 'Index build state and TMDB fill progress', small: true },
    library: { title: 'Library', desc: 'Channel, movie and series counts', small: true },
    watch: { title: 'Watch time', desc: 'Hours and plays today, 7 days, all time', small: true },
    topch: { title: 'Top channels', desc: 'Most watched live channels, 30 days' },
    toptitles: { title: 'Top titles', desc: 'Most watched movies and episodes, 30 days' },
    recent: { title: 'Recent plays', desc: 'Last plays longer than 15 s' },
    link: { title: 'Dispatcharr link', desc: 'Reachability, response time, live and VOD load', small: true },
    about: { title: 'Zapp', desc: 'Version, uptime and start time', small: true },
  };
  const ALL_IDS = Object.keys(BOXES);
  const PANEL_IDS = ['live', 'health', 'usage', 'catalog'];

  // Visible boxes in display order. Drag a box by its title bar to reorder; x removes it, Add box brings it back.
  // Separate from polled stats, so layout changes only move DOM nodes (keyed each) and never touch polling.
  const ORDER_KEY = 'zapp.dashboard.order';
  const BOXES_KEY = 'zapp.dashboard.boxes';
  const read = (k) => {
    try {
      return JSON.parse(localStorage.getItem(k) || 'null');
    } catch {
      return null;
    }
  };
  const store = (k, v, isDef) => {
    try {
      if (isDef) localStorage.removeItem(k);
      else localStorage.setItem(k, JSON.stringify(v));
    } catch {}
  };
  const uniq = (list, allowed) =>
    Array.isArray(list) ? list.filter((x, i) => allowed.includes(x) && list.indexOf(x) === i) : null;
  const loadOrder = () => {
    const shown = uniq(read(BOXES_KEY), ALL_IDS) ?? PANEL_IDS;
    const known = uniq(read(ORDER_KEY), shown) ?? [];
    return [...known, ...shown.filter((x) => !known.includes(x))];
  };
  const sameSet = (a, b) => a.length === b.length && a.every((x) => b.includes(x));
  const saveOrder = (o) => {
    store(ORDER_KEY, o, o.join() === PANEL_IDS.join());
    store(BOXES_KEY, o, sameSet(o, PANEL_IDS));
  };
  let order = $state(loadOrder());
  const hidden = $derived(ALL_IDS.filter((x) => !order.includes(x)));
  let picker = $state(false);
  // Panel sizes: auto by default (box fits its content, CSS only). The corner grip sets a manual size per axis.
  // {id: {w, h}} in px, 0 = auto on that axis; saved on resize end only.
  const SIZES_KEY = 'zapp.dashboard.sizes';
  const MIN_W = 280;
  const MIN_H = 120;
  const MAX_H = 1600;
  // Heights saved before autoscale that equal the old fixed defaults (400, small 220) mean "never resized" -> auto.
  const OLD_H = (id) => (BOXES[id]?.small ? 220 : 400);
  const cleanSizes = (raw) => {
    const out = {};
    if (raw && typeof raw === 'object')
      for (const id of ALL_IDS) {
        const v = raw[id];
        const w = Number(v?.w) >= MIN_W ? Math.round(v.w) : 0;
        const rh = Math.round(Number(v?.h) || 0);
        const h = rh >= MIN_H && rh !== OLD_H(id) ? Math.min(rh, MAX_H) : 0;
        if (w || h) out[id] = { w, h };
      }
    return out;
  };
  const loadSizes = () => cleanSizes(read(SIZES_KEY));
  const saveSizes = (o) => {
    try {
      if (Object.keys(o).length) localStorage.setItem(SIZES_KEY, JSON.stringify(o));
      else localStorage.removeItem(SIZES_KEY);
    } catch {}
  };
  let sizes = $state(loadSizes());
  // Lock: freezes the layout (no drag, resize, add/remove, reset). Part of the layout, so it is saved too.
  const LOCK_KEY = 'zapp.dashboard.locked';
  let locked = $state(read(LOCK_KEY) === true);
  const setLocked = (v) => {
    locked = v;
    store(LOCK_KEY, true, !v);
    if (v) {
      picker = false;
      dragEnd();
    }
  };
  const isDefault = $derived(order.join() === PANEL_IDS.join() && !Object.keys(sizes).length);

  // Saved layout lives on the server (shared by every browser). localStorage keeps the working copy
  // (instant first paint) plus the last known server copy, so the Save button state is right before
  // the one GET on open returns. Nothing here runs on poll.
  const SAVED_KEY = 'zapp.dashboard.saved';
  const canon = (o, sz, lk) =>
    JSON.stringify([o, Object.keys(sz).sort().map((k) => [k, sz[k].w, sz[k].h]), !!lk]);
  const cleanLayout = (l) =>
    l && Array.isArray(l.order)
      ? { order: uniq(l.order, ALL_IDS), sizes: cleanSizes(l.sizes), locked: l.locked === true }
      : null;
  let saved = $state(cleanLayout(read(SAVED_KEY)));
  let saving = $state(false);
  let saveErr = $state('');
  const savedCanon = $derived(saved ? canon(saved.order, saved.sizes, saved.locked) : canon(PANEL_IDS, {}, false));
  const dirty = $derived(canon(order, sizes, locked) !== savedCanon);
  const applyLayout = (l) => {
    order = [...l.order];
    saveOrder(order);
    sizes = { ...l.sizes };
    saveSizes(sizes);
    setLocked(l.locked);
  };
  let layoutDone = false; // server copy fetched once per mount, when the Server tab is first shown
  $effect(() => {
    if (tab !== 'server' || layoutDone) return;
    const ctl = new AbortController();
    fetch('/api/dashboard/layout', { signal: ctl.signal })
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => {
        layoutDone = true;
        if (!d) return;
        const l = cleanLayout(d.layout);
        const prev = saved ? canon(saved.order, saved.sizes, saved.locked) : null;
        const next = l ? canon(l.order, l.sizes, l.locked) : null;
        // A save from another browser (or the first visit here) wins; when the server copy is the one
        // this browser already knew, keep local unsaved edits.
        if (l && next !== prev) applyLayout(l);
        saved = l;
        store(SAVED_KEY, l, !l);
      })
      .catch(() => {});
    return () => ctl.abort();
  });
  const saveLayout = async () => {
    if (saving) return;
    saving = true;
    saveErr = '';
    try {
      const r = await fetch('/api/dashboard/layout', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ order, sizes, locked }),
      });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const l = cleanLayout((await r.json()).layout);
      saved = l;
      store(SAVED_KEY, l, !l);
    } catch (e) {
      saveErr = String(e.message || e);
    } finally {
      saving = false;
    }
  };
  let armId = $state(null); // panel whose title bar got the pointer: only it is draggable
  let dragId = $state(null);
  let dropId = $state(null);
  let dropAfter = $state(false);
  let dropRow = $state(false); // panels side by side: indicator on left/right edge

  const arm = (e, id) => {
    // Only the h2 title bar starts a drag; links/buttons in it and the panel body stay normal.
    armId = !locked && e.button === 0 && e.target.closest('h2') && !e.target.closest('a,button,input') ? id : null;
  };
  const dragStart = (e, id) => {
    if (locked || armId !== id) return e.preventDefault();
    dragId = id;
    e.dataTransfer.effectAllowed = 'move';
    try {
      e.dataTransfer.setData('text/plain', id);
    } catch {}
  };
  const dragOver = (e, id) => {
    if (!dragId) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = 'move';
    const el = e.currentTarget;
    const r = el.getBoundingClientRect();
    const row = r.width < el.parentElement.clientWidth * 0.75;
    const after = row ? e.clientX > r.left + r.width / 2 : e.clientY > r.top + r.height / 2;
    // Only write state on change: dragover fires many times per second.
    if (dropId !== id) dropId = id;
    if (dropAfter !== after) dropAfter = after;
    if (dropRow !== row) dropRow = row;
  };
  const drop = (e, id) => {
    if (!dragId) return;
    e.preventDefault();
    const o = order.filter((x) => x !== dragId);
    if (dragId !== id) {
      const i = o.indexOf(id);
      o.splice(dropAfter ? i + 1 : i, 0, dragId);
    } else o.splice(order.indexOf(dragId), 0, dragId);
    if (o.join() !== order.join()) {
      order = o;
      saveOrder(o);
    }
    dragEnd();
  };
  const dragEnd = () => {
    armId = dragId = dropId = null;
  };
  const resetLayout = () => {
    order = [...PANEL_IDS];
    saveOrder(order);
    sizes = {};
    saveSizes(sizes);
  };
  const addBox = (id) => {
    if (order.includes(id)) return;
    order = [...order, id];
    saveOrder(order);
  };
  const removeBox = (id) => {
    order = order.filter((x) => x !== id);
    saveOrder(order);
    if (sizes[id]) resizeReset(id); // re-added box starts at auto size
  };

  // Resize: pointer drag on the corner grip. Moves write el.style directly (one per animation frame),
  // no state writes or storage until pointerup. Grip is outside the h2, so it never arms a panel drag.
  const resizeStart = (e, id) => {
    if (locked || e.button !== 0) return;
    e.preventDefault();
    e.stopPropagation();
    armId = null;
    const grip = e.currentTarget;
    const el = grip.parentElement;
    const r = el.getBoundingClientRect();
    const x0 = e.clientX;
    const y0 = e.clientY;
    const maxW = el.parentElement.clientWidth;
    let w = r.width;
    let h = r.height;
    // Only the axis the user actually moved becomes manual; the other keeps its saved size or stays auto.
    let widthTouched = false;
    let heightTouched = false;
    let raf = 0;
    const apply = () => {
      raf = 0;
      if (widthTouched) {
        el.style.width = `${w}px`;
        el.style.flex = '0 1 auto';
      }
      if (heightTouched) el.style.height = `${h}px`;
    };
    const move = (ev) => {
      const dx = ev.clientX - x0;
      if (Math.abs(dx) > 2) widthTouched = true;
      if (Math.abs(ev.clientY - y0) > 2) heightTouched = true;
      w = Math.round(Math.min(Math.max(r.width + dx, MIN_W), Math.max(maxW, MIN_W)));
      h = Math.round(Math.min(Math.max(r.height + ev.clientY - y0, MIN_H), MAX_H));
      if (!raf) raf = requestAnimationFrame(apply);
    };
    const end = () => {
      grip.removeEventListener('pointermove', move);
      grip.removeEventListener('pointerup', end);
      grip.removeEventListener('pointercancel', end);
      if (raf) cancelAnimationFrame(raf);
      apply();
      const prev = sizes[id];
      // Untouched axis: keep the earlier saved value (or auto).
      const next = { w: widthTouched ? w : prev?.w || 0, h: heightTouched ? h : prev?.h || 0 };
      if (!next.w && !next.h) return;
      if (prev?.w !== next.w || prev?.h !== next.h) {
        sizes = { ...sizes, [id]: next };
        saveSizes(sizes);
      }
      if (!next.w) {
        el.style.width = '';
        el.style.flex = '';
      }
      if (!next.h) el.style.height = '';
    };
    try {
      grip.setPointerCapture(e.pointerId);
    } catch {}
    grip.addEventListener('pointermove', move);
    grip.addEventListener('pointerup', end);
    grip.addEventListener('pointercancel', end);
  };
  const resizeReset = (id) => {
    if (!sizes[id]) return;
    const { [id]: _, ...rest } = sizes;
    sizes = rest;
    saveSizes(sizes);
  };
</script>

{#snippet meter(label, value, max, text)}
  <div class="meter">
    <div class="ml"><span>{label}</span><span class="mv">{text}</span></div>
    <div class="bar"><div class:hot={pct(value, max) >= 85} style:width={`${pct(value, max)}%`}></div></div>
  </div>
{/snippet}

<div class="dash">
  <header>
    <h1>Dashboard</h1>
    <nav class="tabs" aria-label="Dashboard sections">
      {#each TABS as t (t.id)}
        <a href={t.href} class:on={tab === t.id} aria-current={tab === t.id ? 'page' : undefined}>{t.label}</a>
      {/each}
    </nav>
    {#if tab === 'server'}
    {#if s}<span class="sub">Zapp {s.version} · up {dur(s.uptime)}</span>{/if}
    {#if err}<span class="err">Update failed: {err}</span>{/if}
    {#if s}
      <span class="hint">{locked ? 'Layout locked' : 'Drag a box title to reorder, its corner to resize'}</span>
      <button
        class="reset lock"
        class:on={locked}
        type="button"
        aria-pressed={locked}
        aria-label="Lock layout"
        title={locked ? 'Layout locked · click to unlock and edit' : 'Lock layout (no drag, resize, add or remove)'}
        onclick={() => setLocked(!locked)}
      >
        <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true">
          <rect x="3" y="7" width="10" height="7" rx="1.5" fill="currentColor" />
          <path
            d={locked ? 'M5.5 7V5a2.5 2.5 0 0 1 5 0v2' : 'M5.5 7V5a2.5 2.5 0 0 1 5 0'}
            fill="none"
            stroke="currentColor"
            stroke-width="1.6"
            stroke-linecap="round"
          />
        </svg>
      </button>
      {#if !locked}
        <button class="reset" type="button" aria-expanded={picker} onclick={() => (picker = !picker)}>
          {picker ? 'Done' : 'Add box'}
        </button>
        <button class="reset" type="button" disabled={isDefault} onclick={resetLayout}>Reset layout</button>
      {/if}
      <button
        class="reset save"
        type="button"
        disabled={!dirty || saving}
        title={dirty ? 'Save this layout for every browser' : 'Layout matches the saved one'}
        onclick={saveLayout}
      >
        {#if dirty && !saving}<i class="dot" aria-hidden="true"></i>{/if}{saving ? 'Saving…' : dirty ? 'Save layout' : 'Saved'}
      </button>
      {#if saveErr}<span class="err small">Save failed: {saveErr}</span>{/if}
    {/if}
    {/if}
  </header>

  {#if tab === 'catalog'}
    {#await import('./DashCatalog.svelte') then M}<M.default />{/await}
  {:else}

  {#if s && picker && !locked}
    <div class="picker">
      {#if hidden.length}
        <ul>
          {#each hidden as id (id)}
            <li>
              <button type="button" onclick={() => addBox(id)}>
                <b>+ {BOXES[id].title}</b><span>{BOXES[id].desc}</span>
              </button>
            </li>
          {/each}
        </ul>
      {:else}
        <p class="muted small">All boxes are shown. Remove one with its × to get it back here.</p>
      {/if}
    </div>
  {/if}

  {#if !s}
    <p class="muted">{err ? 'Stats unavailable.' : 'Loading…'}</p>
  {:else}
    {#snippet loading()}<p class="muted">Loading…</p>{/snippet}

    {#snippet zbadge()}<span class="tag zapp" title="Played through Zapp">Zapp</span>{/snippet}

    {#snippet clientLine(c)}
      <div class="cl" title={c.ua || ''}>
        {app(c)}{c.ip ? ` · ${c.ip}` : ''}{c.since ? ` · ${since(c.since)}` : ''}
      </div>
    {/snippet}

    {#snippet bPlaying()}
      {#if st.source !== 'dispatcharr' && dc}
        <p class="muted small notice">Dispatcharr not reachable · showing Zapp's own streams only.</p>
      {/if}
      {#if nowPlaying}
        <ul class="list streams">
          {#each st.live as j, i (i)}
            {@const cnt = j.clients?.length || j.viewers || 0}
            <li>
              <div class="row1">
                <span class="tag live">Live</span>
                {#if j.id != null}<a href={`#/live/${j.id}`}>{j.name}</a>{:else}<span>{j.name}</span>{/if}
                {#if j.zapp}{@render zbadge()}{/if}
              </div>
              <div class="row2 meta">
                {since(j.since)} · {cnt} client{cnt === 1 ? '' : 's'}{j.provider ? ` · ${j.provider}` : ''}{j.res
                  ? ` · ${j.res}`
                  : ''}{j.codec ? ` ${j.codec}` : ''}{j.fps ? ` ${Math.round(j.fps)} fps` : ''}{j.kbps
                  ? ` · ${(j.kbps / 1000).toFixed(1)} Mb/s`
                  : ''}{j.zapp && j.viewers != null ? ` · ${j.viewers} in Zapp` : ''}
                {#if j.fail}· <span class="bad">{j.fail}</span>{:else if j.ready === false}· starting{:else if j.idle > 6}· stalled{/if}
              </div>
              {#each j.clients || [] as c, k (k)}{@render clientLine(c)}{/each}
            </li>
          {/each}
          {#each st.vod as j, i (i)}
            <li>
              <div class="row1">
                <span class="tag">{j.kind === 'episode' ? 'Episode' : 'Movie'}</span>
                {#if j.id != null && href(j)}<a href={href(j)}>{j.name}</a>{:else}<span title={j.name}>{j.name}</span>{/if}
                {#if j.zapp}{@render zbadge()}{/if}
              </div>
              <div class="row2 meta">
                {since(j.since)}{j.pos != null ? ` · at ${dur(j.pos)}${j.dur ? ` / ${dur(j.dur)}` : ''}` : ''}{j.provider
                  ? ` · ${j.provider}`
                  : ''}{j.mode ? ` · ${j.mode}${j.enc ? ` (${j.enc})` : ''}` : ''}{j.paused ? ' · buffered ahead' : ''}{j.idle >
                30
                  ? ` · idle ${dur(j.idle)}`
                  : ''}
              </div>
              {#if j.ua || j.ip}{@render clientLine(j)}{/if}
            </li>
          {/each}
        </ul>
      {:else}
        <p class="muted">{st.source === 'dispatcharr' ? 'Nothing playing in Dispatcharr.' : 'Nothing playing in Zapp.'}</p>
      {/if}
    {/snippet}

    {#snippet bProviders()}
      {#if dc?.providers?.length}
        <ul class="list prov">
          {#each dc.providers as p (p.name)}
            <li class:off={!p.active}>
              <span class="pname">{p.name}</span>
              {#if p.limit}
                <span class="slots">
                  {#each Array(Math.max(p.limit, p.used)) as _, i}<i class:used={i < p.used} class:over={i >= p.limit}></i>{/each}
                </span>
                <span class="meta">{p.used} / {p.limit}</span>
              {:else}
                <span class="meta">{p.used} in use</span>
              {/if}
            </li>
          {/each}
        </ul>
        <p class="muted small">
          Dispatcharr: {n(dc.live_channels)} live channel{dc.live_channels === 1 ? '' : 's'} ({n(dc.live_clients)} clients),
          {n(dc.vod_connections)} VOD connection{dc.vod_connections === 1 ? '' : 's'}
        </p>
      {:else}
        <p class="muted">{dc && !dc.ok ? 'Dispatcharr not reachable.' : 'Loading…'}</p>
      {/if}
    {/snippet}

    {#snippet bCpuRam()}
      {#if sys.cpu != null}
        {@render meter('CPU', sys.cpu, 100, `${sys.cpu}%${sys.cpu_zapp != null ? ` · Zapp ${sys.cpu_zapp}%` : ''}`)}
      {/if}
      {#if sys.ram}
        {@render meter('RAM', sys.ram.used, sys.ram.total,
          `${bytes(sys.ram.used)} / ${bytes(sys.ram.total)}${sys.ram_zapp != null ? ` · Zapp ${bytes(sys.ram_zapp)}` : ''}`)}
      {/if}
    {/snippet}

    {#snippet bLoad()}
      {#if sys.load}<p class="muted small">Load {sys.load.join(' · ')} on {sys.cores} cores</p>{/if}
    {/snippet}

    {#snippet bDisk()}
      {#if sys.tmp}
        {@render meter('Segments tmp', sys.tmp.used, sys.tmp.total, `${bytes(sys.tmp.used)} / ${bytes(sys.tmp.total)}`)}
      {:else}
        <p class="muted small">No disk info.</p>
      {/if}
    {/snippet}

    {#snippet bGpu()}
      {#each sys.gpu || [] as g, i (i)}
        {@render meter(`GPU ${g.name}`, g.util, 100,
          `${g.util ?? '–'}% · enc ${g.enc ?? '–'}% · dec ${g.dec ?? '–'}% · ${g.temp ?? '–'}°C`)}
        {@render meter('GPU memory', g.mem_used, g.mem_total, `${n(g.mem_used)} / ${n(g.mem_total)} MiB`)}
      {:else}
        <p class="muted small">No GPU found.</p>
      {/each}
    {/snippet}

    {#snippet bIndex()}
      {#each [['Movies', s.index.movies, s.catalog.movies], ['Series', s.index.series, s.catalog.series]] as [label, ix, c] (label)}
        {#if c && c.tmdb_ids}
          {@render meter(`${label} TMDB fill`, c.filled, c.tmdb_ids,
            `${pct(c.filled, c.tmdb_ids)}% (${n(c.filled)} / ${n(c.tmdb_ids)})${ix.filling ? ` · ${ix.rate || 0}/s` : ''}`)}
        {/if}
        <p class="muted small">
          {label}: {ix.building ? 'building index…' : ix.ready ? `indexed ${ago(ix.built_at)}` : 'not indexed yet'}
        </p>
      {/each}
    {/snippet}

    {#snippet bLibrary()}
      <div class="kpis">
        <div><b>{n(s.catalog.channels)}</b><span>channels</span></div>
        <div><b>{n(s.catalog.movies?.count)}</b><span>movies</span></div>
        <div><b>{n(s.catalog.series?.count)}</b><span>series</span></div>
      </div>
    {/snippet}

    {#snippet bWatch()}
      {#if usage}
        <div class="kpis">
          <div><b>{dur(usage.today.secs)}</b><span>today · {usage.today.plays} plays</span></div>
          <div><b>{dur(usage.week.secs)}</b><span>7 days · {usage.week.plays} plays</span></div>
          <div><b>{dur(usage.all.secs)}</b><span>all time · {usage.all.plays} plays</span></div>
        </div>
      {:else}{@render loading()}{/if}
    {/snippet}

    {#snippet bTopCh()}
      {#if !usage}{@render loading()}
      {:else if usage.top_channels.length}
        <ol class="top">
          {#each usage.top_channels as c (c.id)}
            <li><a href={`#/live/${c.id}`}>{c.name}</a><span class="meta">{dur(c.secs)}</span></li>
          {/each}
        </ol>
      {:else}<p class="muted small">No plays yet.</p>{/if}
    {/snippet}

    {#snippet bTopTitles()}
      {#if !usage}{@render loading()}
      {:else if usage.top_titles.length}
        <ol class="top">
          {#each usage.top_titles as t (t.kind + t.id)}
            <li>
              {#if href(t)}<a href={href(t)}>{t.name}</a>{:else}<span>{t.name}</span>{/if}
              <span class="meta">{dur(t.secs)}</span>
            </li>
          {/each}
        </ol>
      {:else}<p class="muted small">No plays yet.</p>{/if}
    {/snippet}

    {#snippet bRecent()}
      {#if !usage}{@render loading()}
      {:else if usage.recent.length}
        <ul class="list">
          {#each usage.recent as r, i (i)}
            <li>
              <span class="tag" class:live={r.kind === 'live'}>{r.kind === 'live' ? 'Live' : r.kind === 'episode' ? 'Episode' : 'Movie'}</span>
              {#if href(r)}<a href={href(r)}>{r.name}</a>{:else}<span>{r.name}</span>{/if}
              <span class="meta">{ago(r.start)} · {dur(r.secs)}</span>
            </li>
          {/each}
        </ul>
      {:else}<p class="muted small">Plays longer than 15 s show up here.</p>{/if}
    {/snippet}

    {#snippet bLink()}
      {#if dc}
        <p><span class="pill" class:on={dc.ok} class:down={!dc.ok}>{dc.ok ? 'Connected' : 'Not reachable'}</span></p>
        <p class="muted small">
          Checked {ago(dc.checked)}{dc.ms != null ? ` · ${dc.ms} ms` : ''}
        </p>
        {#if dc.ok}
          <p class="muted small">
            {n(dc.live_channels)} live channel{dc.live_channels === 1 ? '' : 's'} · {n(dc.live_clients)} clients ·
            {n(dc.vod_connections)} VOD
          </p>
        {/if}
      {:else}{@render loading()}{/if}
    {/snippet}

    {#snippet bAbout()}
      <div class="kpis two">
        <div><b>{s.version}</b><span>version</span></div>
        <div><b>{dur(s.uptime)}</b><span>uptime</span></div>
      </div>
      <p class="muted small">Started {new Date((s.now - s.uptime) * 1000).toLocaleString()}</p>
    {/snippet}

    <div class="grid" class:locked>
      {#each order as id (id)}
        <!-- svelte-ignore a11y_no_static_element_interactions (mouse drag only; order also resettable) -->
        <section
          class:small={BOXES[id].small}
          class:dragging={dragId === id}
          class:drop-before={dropId === id && !dropAfter}
          class:drop-after={dropId === id && dropAfter}
          class:row={dropRow}
          draggable={!locked && armId === id}
          onpointerdown={(e) => arm(e, id)}
          onpointerup={() => (armId = null)}
          ondragstart={(e) => dragStart(e, id)}
          ondragover={(e) => dragOver(e, id)}
          ondrop={(e) => drop(e, id)}
          ondragend={dragEnd}
          style:width={sizes[id]?.w ? `${sizes[id].w}px` : null}
          style:flex={sizes[id]?.w ? '0 1 auto' : null}
          style:height={sizes[id]?.h ? `${sizes[id].h}px` : null}
        >
          <div class="pbody">
            <h2>
              <span class="ttl">{BOXES[id].title}</span>
              {#if id === 'live' || id === 'playing'}<span class="pill" class:on={nowPlaying}>{nowPlaying} playing</span>{/if}
              {#if !locked}<button class="x" type="button" title="Remove box" aria-label={`Remove ${BOXES[id].title}`} onclick={() => removeBox(id)}>×</button>{/if}
            </h2>
            {#if id === 'live'}
              {@render bPlaying()}
              <h3>Provider connections</h3>
              {@render bProviders()}
            {:else if id === 'health'}
              {@render bCpuRam()}
              {#if sys.tmp}{@render bDisk()}{/if}
              {@render bGpu()}
              {@render bLoad()}
              <h3>Index</h3>
              {@render bIndex()}
            {:else if id === 'usage'}
              {@render bWatch()}
              {#if usage}
                <div class="cols">
                  <div>
                    <h3>Top channels <span class="muted small">30 days</span></h3>
                    {@render bTopCh()}
                  </div>
                  <div>
                    <h3>Top titles <span class="muted small">30 days</span></h3>
                    {@render bTopTitles()}
                  </div>
                </div>
                <h3>Recent</h3>
                {@render bRecent()}
              {/if}
            {:else if id === 'catalog'}
              {@render bLibrary()}
              {#each [['Movies', s.catalog.movies, s.index.movies], ['Series', s.catalog.series, s.index.series]] as [label, c, ix] (label)}
                {#if c}
                  {@render meter(`${label} with TMDB id`, c.with_tmdb, c.count, `${pct(c.with_tmdb, c.count)}% (${n(c.with_tmdb)})`)}
                  {@render meter(`${label} TMDB details`, c.matched, c.tmdb_ids, `${pct(c.matched, c.tmdb_ids)}% (${n(c.matched)})`)}
                  <p class="muted small">Last index: {ix.built_at ? new Date(ix.built_at * 1000).toLocaleString() : 'never'}</p>
                {/if}
              {/each}
            {:else if id === 'playing'}{@render bPlaying()}
            {:else if id === 'providers'}{@render bProviders()}
            {:else if id === 'cpuram'}{@render bCpuRam()}{@render bLoad()}
            {:else if id === 'gpu'}{@render bGpu()}
            {:else if id === 'disk'}{@render bDisk()}
            {:else if id === 'index'}{@render bIndex()}
            {:else if id === 'library'}{@render bLibrary()}
            {:else if id === 'watch'}{@render bWatch()}
            {:else if id === 'topch'}{@render bTopCh()}
            {:else if id === 'toptitles'}{@render bTopTitles()}
            {:else if id === 'recent'}{@render bRecent()}
            {:else if id === 'link'}{@render bLink()}
            {:else if id === 'about'}{@render bAbout()}{/if}
          </div>
          {#if !locked}
            <!-- svelte-ignore a11y_no_static_element_interactions (mouse/touch resize; Reset layout restores sizes) -->
            <div
              class="grip"
              title={sizes[id] ? 'Drag to resize · double-click for auto size' : 'Auto size · drag to resize · double-click for auto size'}
              onpointerdown={(e) => resizeStart(e, id)}
              ondblclick={() => resizeReset(id)}
            ></div>
            {#if sizes[id]}
              <button class="auto" type="button" title="Back to auto size (fit content)" onclick={() => resizeReset(id)}>auto</button>
            {/if}
          {/if}
        </section>
      {:else}
        <p class="muted">No boxes shown. Use Add box to bring some back.</p>
      {/each}
    </div>
  {/if}
  {/if}
</div>

<style>
  .dash {
    height: 100%;
    overflow-y: auto;
    padding: 4px 8px 24px;
    box-sizing: border-box;
  }
  header {
    display: flex;
    flex-wrap: wrap;
    align-items: baseline;
    gap: 6px 14px;
    margin-bottom: 16px;
  }
  h1 {
    margin: 0;
    font-size: 22px;
  }
  .tabs {
    display: flex;
    gap: 2px;
    padding: 2px;
    border-radius: 8px;
    background: var(--hover);
    align-self: center;
  }
  .tabs a {
    padding: 4px 14px;
    border-radius: 6px;
    font-size: 13px;
    font-weight: 600;
    color: var(--muted);
    text-decoration: none;
  }
  .tabs a:hover {
    color: var(--text);
  }
  .tabs a.on {
    background: var(--surface);
    color: var(--text);
    box-shadow: 0 1px 2px rgba(0, 0, 0, 0.2);
  }
  .tabs a:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 1px;
  }
  .sub,
  .muted {
    color: var(--muted);
  }
  .err,
  .bad {
    color: #ff7a7a;
  }
  .small {
    font-size: 13px;
  }
  /* Flex-wrap instead of grid so a user-set width is honoured; default panels share rows evenly. */
  .grid {
    display: flex;
    flex-wrap: wrap;
    gap: 16px;
    align-items: flex-start;
  }
  /* Auto size by default: height fits content (no inner scroll), also when locked. A manual size from the grip
     sets inline width/height; then .pbody scrolls if content overflows. align-items:flex-start on .grid keeps
     a tall box from stretching its row siblings. */
  section {
    flex: 1 1 100%;
    min-width: min(100%, 280px);
    max-width: 100%;
    min-height: 120px;
    box-sizing: border-box;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    position: relative;
    display: flex;
    flex-direction: column;
  }
  section.small {
    flex-basis: 100%;
  }
  .pbody {
    flex: 1 1 auto;
    min-height: 0;
    overflow: auto;
    overscroll-behavior: contain;
    padding: 16px 18px;
    border-radius: inherit;
    contain: content;
  }
  .grip {
    position: absolute;
    right: 1px;
    bottom: 1px;
    width: 16px;
    height: 16px;
    cursor: nwse-resize;
    touch-action: none;
    z-index: 2;
    border-bottom-right-radius: var(--radius);
    background: linear-gradient(
      135deg,
      transparent 0 45%,
      var(--muted) 45% 52%,
      transparent 52% 64%,
      var(--muted) 64% 71%,
      transparent 71%
    );
    opacity: 0.55;
  }
  .grip:hover {
    opacity: 1;
  }
  .auto {
    position: absolute;
    right: 18px;
    bottom: 2px;
    z-index: 2;
    padding: 0 4px;
    font-size: 10px;
    line-height: 14px;
    color: var(--muted);
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 4px;
    cursor: pointer;
    opacity: 0.6;
  }
  .auto:hover {
    opacity: 1;
    color: var(--text);
  }
  .pbody > :global(h2:first-child) {
    cursor: grab;
    user-select: none;
    position: sticky;
    top: -16px;
    margin-top: -16px;
    padding: 16px 0 8px;
    margin-bottom: 4px;
    background: var(--surface);
    z-index: 1;
  }
  .pbody > :global(h2:first-child)::before {
    content: '⠿';
    color: var(--muted);
    font-size: 14px;
    margin-right: -4px;
    opacity: 0.6;
  }
  .pbody > :global(h2:first-child:hover)::before {
    opacity: 1;
  }
  .grid.locked .pbody > :global(h2:first-child) {
    cursor: auto;
    user-select: text;
  }
  .grid.locked .pbody > :global(h2:first-child)::before {
    content: none;
  }
  .reset.lock {
    display: inline-flex;
    align-items: center;
    padding: 3px 7px;
    color: var(--muted);
  }
  .lock.on {
    color: var(--accent);
    border-color: var(--accent);
  }
  section.dragging {
    opacity: 0.45;
  }
  section.drop-before::after,
  section.drop-after::after {
    content: '';
    position: absolute;
    left: 8px;
    right: 8px;
    height: 3px;
    border-radius: 2px;
    background: var(--accent);
    pointer-events: none;
  }
  section.drop-before::after {
    top: -10px;
  }
  section.drop-after::after {
    bottom: -10px;
  }
  section.row.drop-before::after,
  section.row.drop-after::after {
    top: 8px;
    bottom: 8px;
    left: auto;
    right: auto;
    width: 3px;
    height: auto;
  }
  section.row.drop-before::after {
    left: -10px;
  }
  section.row.drop-after::after {
    right: -10px;
  }
  .hint {
    margin-left: auto;
    font-size: 12px;
    color: var(--muted);
  }
  .reset {
    font: inherit;
    font-size: 12px;
    padding: 3px 10px;
    border-radius: 6px;
    border: 1px solid var(--border);
    background: var(--hover);
    color: var(--text);
    cursor: pointer;
  }
  .reset:disabled {
    opacity: 0.5;
    cursor: default;
  }
  h2 {
    margin: 0 0 12px;
    font-size: 16px;
    display: flex;
    align-items: center;
    gap: 10px;
  }
  h3 {
    margin: 18px 0 8px;
    font-size: 13px;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: var(--muted);
  }
  h3 .small {
    text-transform: none;
    letter-spacing: 0;
    font-weight: 400;
  }
  .pill {
    font-size: 12px;
    font-weight: 500;
    padding: 2px 8px;
    border-radius: 99px;
    background: var(--hover);
    color: var(--muted);
  }
  .pill.on {
    background: var(--accent-soft);
    color: var(--accent);
  }
  .pill.down {
    color: #ff7a7a;
  }
  .ttl {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .x {
    margin-left: auto;
    flex: none;
    font: inherit;
    font-size: 16px;
    line-height: 1;
    width: 24px;
    height: 24px;
    padding: 0;
    border: 0;
    border-radius: 6px;
    background: transparent;
    color: var(--muted);
    cursor: pointer;
  }
  .x:hover,
  .x:focus-visible {
    background: var(--hover);
    color: var(--text);
  }
  .picker {
    margin: -6px 0 16px;
    padding: 10px;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--radius);
  }
  .picker ul {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(min(100%, 240px), 1fr));
    gap: 6px;
  }
  .picker button {
    width: 100%;
    text-align: left;
    font: inherit;
    padding: 8px 10px;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: var(--panel);
    color: var(--text);
    cursor: pointer;
    display: flex;
    flex-direction: column;
    gap: 2px;
  }
  .picker button:hover,
  .picker button:focus-visible {
    background: var(--hover);
  }
  .picker b {
    font-size: 13px;
  }
  .picker span {
    font-size: 12px;
    color: var(--muted);
  }
  .kpis.two {
    grid-template-columns: repeat(2, 1fr);
  }
  p {
    margin: 6px 0;
  }
  ul,
  ol {
    list-style: none;
    margin: 0;
    padding: 0;
  }
  .list li,
  .top li {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 6px 0;
    border-bottom: 1px solid var(--divider);
    min-width: 0;
  }
  .list li:last-child,
  .top li:last-child {
    border-bottom: 0;
  }
  .list a,
  .list span:not(.tag):not(.meta),
  .top a,
  .top span:not(.meta) {
    flex: 1;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  a {
    color: var(--text);
    text-decoration: none;
  }
  a:hover {
    color: var(--accent);
  }
  .meta {
    color: var(--muted);
    font-size: 13px;
    white-space: nowrap;
    flex: none;
    font-variant-numeric: tabular-nums;
  }
  .tag {
    flex: none;
    font-size: 11px;
    font-weight: 600;
    padding: 2px 6px;
    border-radius: 6px;
    background: var(--hover);
    color: var(--muted);
  }
  .tag.live {
    background: var(--accent-soft);
    color: var(--accent);
  }
  .tag.zapp {
    background: var(--accent);
    color: var(--on-accent);
  }
  .streams li {
    display: block;
  }
  .streams .row1 {
    display: flex;
    align-items: center;
    gap: 8px;
    min-width: 0;
  }
  .streams .row2 {
    display: block;
    white-space: normal;
    margin-top: 2px;
  }
  .streams .cl {
    font-size: 12px;
    color: var(--muted);
    padding-left: 10px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .notice {
    margin-top: 0;
  }
  .save {
    display: inline-flex;
    align-items: center;
    gap: 6px;
  }
  .dot {
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: var(--accent);
  }
  .prov li.off {
    opacity: 0.5;
  }
  .pname {
    flex: 1;
  }
  .slots {
    display: flex;
    gap: 3px;
    flex: none;
  }
  .slots i {
    width: 10px;
    height: 10px;
    border-radius: 3px;
    background: var(--hover);
    border: 1px solid var(--border);
  }
  .slots i.used {
    background: var(--accent);
    border-color: var(--accent);
  }
  .slots i.over {
    background: #ff7a7a;
    border-color: #ff7a7a;
  }
  .meter {
    margin: 10px 0;
  }
  .ml {
    display: flex;
    justify-content: space-between;
    gap: 10px;
    font-size: 13px;
    margin-bottom: 4px;
  }
  .mv {
    color: var(--muted);
    font-variant-numeric: tabular-nums;
    text-align: right;
  }
  .bar {
    height: 6px;
    border-radius: 3px;
    background: var(--hover);
    overflow: hidden;
  }
  .bar div {
    height: 100%;
    background: var(--accent);
    border-radius: 3px;
    transition: width 0.4s ease;
  }
  .bar div.hot {
    background: #ffb347;
  }
  .kpis {
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 10px;
    margin-bottom: 6px;
  }
  .kpis div {
    background: var(--panel);
    border-radius: 10px;
    padding: 10px 12px;
    display: flex;
    flex-direction: column;
    gap: 2px;
    min-width: 0;
  }
  .kpis b {
    font-size: 20px;
    font-variant-numeric: tabular-nums;
  }
  .kpis span {
    font-size: 12px;
    color: var(--muted);
  }
  .cols {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
    gap: 0 18px;
  }
  @media (max-width: 500px) {
    .dash {
      padding: 0 0 16px;
    }
    .hint {
      display: none;
    }
    .lock {
      margin-left: auto;
    }
  }
</style>
