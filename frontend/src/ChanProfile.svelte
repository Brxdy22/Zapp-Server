<script>
  // Settings > Channel profile (lazy chunk, 1.1): limit Zapp to one Dispatcharr channel profile, or all channels
  // (default). Saved as the shared setting channelProfile; the server filters the channel list, guide, favourites
  // and reminders for every browser and TV (channels.py). One GET on open, one PUT per change. Admins, web only
  // (TVs may not change settings: devices.DENY).
  import { t, tp } from './i18n.svelte.js';
  import { syncClick } from './data.svelte.js';
  import { cpOptions, cpValue } from './chprof.js';

  let list = $state(null); // [{id, name, count}], null while loading
  let cur = $state('all');
  let msg = $state('');
  let bad = $state(false);
  let busy = $state(false);

  async function load() {
    try {
      const r = await fetch('/api/settings/channel-profiles');
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const d = await r.json();
      list = d.profiles || [];
      cur = d.current ?? 'all';
    } catch (e) {
      list = [];
      bad = true;
      msg = t('common.failed', { error: e.message || e });
    }
  }
  load();

  async function save(raw) {
    const v = cpValue(raw);
    if (v === cur || busy) return;
    const was = cur;
    cur = v;
    busy = true;
    msg = '';
    try {
      const r = await fetch('/api/settings', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ channelProfile: v }),
      });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      bad = false;
      msg = t('chprof.saved');
      setTimeout(() => syncClick(), 3000); // the server reloads channels in the background: pick it up here soon
    } catch (e) {
      cur = was;
      bad = true;
      msg = t('common.failed', { error: e.message || e });
    } finally {
      busy = false;
    }
  }
</script>

<section aria-labelledby="chprof-h">
  <h2 id="chprof-h">{t('chprof.title')}</h2>
  <div class="row">
    <small id="chprof-hint">{t('chprof.hint')}</small>
    {#if list === null}
      <small>{t('common.loading')}</small>
    {:else if !bad}
      <select id="chprof-sel" aria-labelledby="chprof-h" aria-describedby="chprof-hint" disabled={busy}
        value={String(cur)} onchange={(e) => save(e.currentTarget.value)}>
        {#each cpOptions(list, cur, t('chprof.all'), (n) => tp('chprof.count', n), (id) => t('chprof.missing', { id })) as o (o.value)}
          <option value={o.value}>{o.label}</option>
        {/each}
      </select>
    {/if}
    {#if msg}<p class="msg" class:bad role="status">{msg}</p>{/if}
  </div>
</section>

<style>
  /* same look as EpgOffset.svelte / Settings.svelte (scoped styles) */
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
    flex-direction: column;
    gap: 8px;
    padding: 8px 0 12px;
  }
  small {
    color: var(--muted);
  }
  select {
    font: inherit;
    font-size: 0.85rem;
    padding: 6px 10px;
    border-radius: 8px;
    border: 1px solid var(--border);
    background: var(--block);
    color: var(--text);
    max-width: 100%;
    align-self: flex-start;
  }
  select:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 2px;
  }
  .msg {
    margin: 0;
    font-size: 0.8rem;
    color: var(--muted);
  }
  .msg.bad {
    color: #ff8a80;
  }
  :global(html.light) .msg.bad {
    color: #bf2727;
  }
</style>
