<script>
  // Settings tab (lazy chunk). Player + Layout/UI values live in settings.svelte.js (applied at once,
  // saved on the server in the background). Data/Server buttons call /api/settings/action/<name>;
  // destructive ones ask in the page first. TMDB status polls only while a job runs and the tab is visible.
  import { S, UI, setSetting } from './settings.svelte.js';
  import { fitTiles } from './player.svelte.js';
  import AuthSettings from './AuthSettings.svelte';

  const TILES = [1, 2, 4];
  const LAT = [
    ['low', 'Low', '~8 s behind live. Fastest, may stall on bursty channels.'],
    ['normal', 'Normal', '~12 s behind live. Rides out most upstream gaps.'],
    ['safe', 'Safe', '~18 s behind live. Steadiest on slow or bursty sources.'],
  ];
  const STEPS = [10, 15, 20, 30];

  function tiles(n) {
    setSetting('maxTiles', n);
    fitTiles();
  }

  // ---------- in-page confirm + action state ----------
  let arm = $state(null); // action waiting for its confirm click
  let armT = 0;
  let busy = $state(null);
  let msg = $state({}); // action -> result line
  function ask(name) {
    arm = name;
    clearTimeout(armT);
    armT = setTimeout(() => (arm = null), 8000);
  }
  function cancel() {
    arm = null;
    clearTimeout(armT);
  }
  $effect(() => () => clearTimeout(armT));

  const lsDrop = (test) => {
    try {
      for (let i = localStorage.length - 1; i >= 0; i--) {
        const k = localStorage.key(i);
        if (k && test(k)) localStorage.removeItem(k);
      }
    } catch {}
  };

  async function post(name) {
    const r = await fetch(`/api/settings/action/${name}`, { method: 'POST' });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    return r.json();
  }

  const RUN = {
    reindex: async () => {
      const d = await post('reindex');
      poll();
      return d.started ? 'Rebuild started. Channels and guide refresh on next load.' : 'A rebuild is already running.';
    },
    'tmdb-refill': async () => {
      const d = await post('tmdb-refill');
      poll();
      if (!d.on) return 'TMDB is not set up.';
      return d.started ? 'Fill started (failed titles retried).' : 'Failed titles queued for the running or next fill.';
    },
    'clear-posters': async () => `Removed ${(await post('clear-posters')).files} cached images. They reload on demand.`,
    'clear-continue': async () => {
      const d = await post('clear-continue');
      lsDrop((k) => k.startsWith('zapp.lastep.'));
      return `Cleared ${d.rows} resume points.`;
    },
    'clear-history': async () => `Cleared ${(await post('clear-history')).rows} plays.`,
    boxes: async () => {
      lsDrop((k) => k.startsWith('zapp.dashboard.') || k.startsWith('zapp.dashcat.'));
      const rs = await Promise.all(
        ['/api/dashboard/layout', '/api/dashboard/layout?tab=catalog'].map((u) => fetch(u, { method: 'DELETE' }))
      );
      if (rs.some((r) => !r.ok)) throw new Error('server copy not cleared');
      return 'Dashboard boxes back to default (both tabs, every browser).';
    },
    float: async () => {
      try {
        localStorage.removeItem('zapp.float');
      } catch {}
      UI.floatReset++;
      return 'Floating players back to the default corner.';
    },
  };
  async function run(name) {
    cancel();
    if (busy) return;
    busy = name;
    msg[name] = '';
    try {
      msg[name] = await RUN[name]();
    } catch (e) {
      msg[name] = `Failed: ${e.message || e}`;
    } finally {
      busy = null;
    }
  }

  // ---------- index / TMDB status ----------
  let fill = $state({ movie: null, series: null });
  let pollT = 0;
  let alive = true;
  async function load() {
    try {
      const [m, s] = await Promise.all(
        ['movie', 'series'].map((k) => fetch(`/api/vod/fill?kind=${k}`).then((r) => (r.ok ? r.json() : null)))
      );
      if (alive) fill = { movie: m, series: s };
    } catch {}
  }
  async function poll() {
    clearTimeout(pollT);
    await load();
    if (!alive) return;
    const running = fill.movie?.running || fill.series?.running;
    if (running && !document.hidden) pollT = setTimeout(poll, 4000);
  }
  $effect(() => {
    const t = setTimeout(poll, 0); // after first paint of the page
    const vis = () => !document.hidden && poll();
    document.addEventListener('visibilitychange', vis);
    return () => {
      alive = false;
      clearTimeout(t);
      clearTimeout(pollT);
      document.removeEventListener('visibilitychange', vis);
    };
  });
  const fillLine = (f) =>
    !f ? '…' : !f.ready ? 'index not built yet' : `${f.done}/${f.total} (${f.pct}%)${f.running ? `, filling ${f.rate}/s` : ''}`;
</script>

{#snippet seg(list, cur, pick, label)}
  <div class="seg" role="group" aria-label={label}>
    {#each list as v (v)}
      <button class:on={cur === v} aria-pressed={cur === v} onclick={() => pick(v)}>{v}</button>
    {/each}
  </div>
{/snippet}

{#snippet toggle(on, flip, label)}
  <button class="tog" class:on role="switch" aria-checked={on} aria-label={label} onclick={flip}>
    <span></span>
  </button>
{/snippet}

{#snippet act(name, label, danger, confirmText)}
  <div class="act">
    {#if arm === name}
      <span class="sure">{confirmText}</span>
      <button class="btn danger" onclick={() => run(name)}>Yes, {label.toLowerCase()}</button>
      <button class="btn" onclick={cancel}>Cancel</button>
    {:else}
      <button class="btn" class:danger disabled={!!busy} onclick={() => (danger ? ask(name) : run(name))}>
        {busy === name ? 'Working…' : label}
      </button>
    {/if}
    {#if msg[name]}<span class="msg" class:bad={msg[name].startsWith('Failed')}>{msg[name]}</span>{/if}
  </div>
{/snippet}

<div class="set">
  <h1>Settings</h1>

  <section>
    <h2>Player</h2>
    <div class="row">
      <div class="lbl"><b>Max tiles</b><small>Live multiview layouts offered (1, 2 or 4 tiles).</small></div>
      {@render seg(TILES, S.maxTiles, tiles, 'Max tiles')}
    </div>
    <div class="row">
      <div class="lbl">
        <b>Live latency</b><small>{LAT.find((l) => l[0] === S.liveLatency)[2]} Applies on the next channel start.</small>
      </div>
      <div class="seg" role="group" aria-label="Live latency">
        {#each LAT as [v, name] (v)}
          <button class:on={S.liveLatency === v} aria-pressed={S.liveLatency === v} onclick={() => setSetting('liveLatency', v)}
            >{name}</button
          >
        {/each}
      </div>
    </div>
    <div class="row">
      <div class="lbl"><b>Skip step</b><small>Seconds per skip in movies, episodes and live rewind.</small></div>
      {@render seg(STEPS, S.skipStep, (v) => setSetting('skipStep', v), 'Skip step in seconds')}
    </div>
    <div class="row">
      <div class="lbl"><b>Autoplay next episode</b><small>Short countdown at the end of an episode.</small></div>
      {@render toggle(S.autoNext, () => setSetting('autoNext', !S.autoNext), 'Autoplay next episode')}
    </div>
  </section>

  <section>
    <h2>Layout / UI</h2>
    <div class="row">
      <div class="lbl"><b>Wide Live player</b><small>Full-width player, channel details under it.</small></div>
      {@render toggle(S.guideWide, () => setSetting('guideWide', !S.guideWide), 'Wide Live player')}
    </div>
    <div class="row">
      <div class="lbl"><b>Dashboard boxes</b><small>Order, sizes and lock of both Dashboard tabs.</small></div>
      {@render act('boxes', 'Reset', true, 'Reset for every browser?')}
    </div>
    <div class="row">
      <div class="lbl"><b>Floating player position</b><small>Mini player back to its default corner and size.</small></div>
      {@render act('float', 'Reset', false, '')}
    </div>
  </section>

  <section>
    <h2>Data / Server</h2>
    <div class="row">
      <div class="lbl">
        <b>Rebuild index</b><small>Reload movies and series from Dispatcharr now (normally daily).</small>
      </div>
      {@render act('reindex', 'Rebuild', false, '')}
    </div>
    <div class="row">
      <div class="lbl">
        <b>TMDB details</b>
        <small>Movies {fillLine(fill.movie)} · Series {fillLine(fill.series)}</small>
      </div>
      {@render act('tmdb-refill', 'Refill', false, '')}
    </div>
    <div class="row">
      <div class="lbl"><b>Poster cache</b><small>Cached posters and episode stills. Pages load slower until refilled.</small></div>
      {@render act('clear-posters', 'Clear', true, 'Clear all cached images?')}
    </div>
    <div class="row">
      <div class="lbl">
        <b>Continue watching</b><small>Zapp's resume points. Progress synced from AerioTV stays.</small>
      </div>
      {@render act('clear-continue', 'Clear', true, 'Forget all resume points?')}
    </div>
    <div class="row">
      <div class="lbl"><b>Watch history</b><small>Play log behind usage stats and "because you watched" rows.</small></div>
      {@render act('clear-history', 'Clear', true, 'Delete the whole play log?')}
    </div>
  </section>

  <AuthSettings />
  {#await import('./Devices.svelte') then M}<M.default />{/await}
</div>

<style>
  .set {
    height: 100%;
    overflow-y: auto;
    padding: 4px 8px 32px;
    box-sizing: border-box;
    max-width: 860px;
  }
  h1 {
    margin: 0 0 14px;
    font-size: 1.5rem;
  }
  section {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    padding: 4px 16px;
    margin-bottom: 18px;
  }
  h2 {
    margin: 12px 0 4px;
    font-size: 0.8rem;
    letter-spacing: 0.06em;
    text-transform: uppercase;
    color: var(--muted);
  }
  .row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 8px 16px;
    padding: 12px 0;
    border-top: 1px solid var(--divider);
  }
  h2 + .row {
    border-top: 0;
  }
  .lbl {
    display: flex;
    flex-direction: column;
    gap: 3px;
    min-width: 0;
    flex: 1 1 260px;
  }
  small {
    color: var(--muted);
    font-size: 0.8rem;
  }
  .seg {
    display: inline-flex;
    border: 1px solid var(--border);
    border-radius: 8px;
    overflow: hidden;
  }
  .seg button {
    background: none;
    border: 0;
    border-left: 1px solid var(--border);
    color: var(--text);
    font: inherit;
    font-size: 0.85rem;
    padding: 6px 12px;
    min-width: 40px;
    cursor: pointer;
  }
  .seg button:first-child {
    border-left: 0;
  }
  .seg button:hover {
    background: var(--hover);
  }
  .seg button.on {
    background: var(--accent);
    color: var(--on-accent);
    font-weight: 600;
  }
  .tog {
    width: 44px;
    height: 24px;
    border-radius: 12px;
    border: 1px solid var(--border);
    background: var(--block);
    padding: 0;
    position: relative;
    cursor: pointer;
    flex: none;
  }
  .tog span {
    position: absolute;
    top: 2px;
    left: 2px;
    width: 18px;
    height: 18px;
    border-radius: 50%;
    background: var(--muted);
    transition: transform 0.12s;
  }
  .tog.on {
    background: var(--accent);
    border-color: var(--accent);
  }
  .tog.on span {
    transform: translateX(20px);
    background: var(--on-accent);
  }
  .act {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    justify-content: flex-end;
    gap: 6px 8px;
    max-width: 100%;
  }
  .btn {
    background: var(--block);
    border: 1px solid var(--border);
    color: var(--text);
    font: inherit;
    font-size: 0.85rem;
    padding: 6px 14px;
    border-radius: 8px;
    cursor: pointer;
  }
  .btn:hover:not(:disabled) {
    background: var(--block-hover);
  }
  .btn:disabled {
    opacity: 0.5;
    cursor: default;
  }
  .btn.danger {
    color: #ff8a80;
  }
  .sure {
    font-size: 0.85rem;
    color: var(--text);
  }
  .msg {
    flex-basis: 100%;
    text-align: right;
    font-size: 0.8rem;
    color: var(--muted);
  }
  .msg.bad {
    color: #ff8a80;
  }
  @media (prefers-color-scheme: light) {
    .btn.danger,
    .msg.bad {
      color: #c62828;
    }
  }
</style>
