<script>
  // Settings > Providers (lazy chunk): the order Zapp tries a movie's or episode's sources in when a title
  // sits at several providers. First = preferred; one that fails falls back to the next (sources.py).
  // Saved as the shared setting providerOrder (account ids); empty = auto-best. Two small GETs on open,
  // one PUT per change. Keyboard: Up/Down buttons, or ArrowUp / ArrowDown on a row's grip.
  import { tick } from 'svelte';
  import { t } from './i18n.svelte.js';
  import { TV } from './tv.js';

  let list = $state(null); // [{id, name}] in the shown order, null while loading
  let custom = $state(false); // an order is saved (else: Dispatcharr priority = auto)
  let msg = $state('');
  let bad = $state(false);
  let dragI = $state(-1);
  let overI = $state(-1);
  let rows = [];
  let moving = $state(-1); // TV: row in move mode (OK on its grip), -1 = none

  async function load() {
    try {
      const [a, s] = await Promise.all([
        fetch('/api/vod/providers').then((r) => (r.ok ? r.json() : { providers: [] })),
        fetch('/api/settings').then((r) => (r.ok ? r.json() : { settings: {} })),
      ]);
      const all = a.providers || [];
      const order = s.settings?.providerOrder || [];
      const pos = new Map(order.map((id, i) => [id, i]));
      custom = order.length > 0;
      // saved order first, then accounts added since (priority order)
      list = all
        .map((p, i) => ({ p, k: pos.has(p.id) ? pos.get(p.id) : order.length + i }))
        .sort((x, y) => x.k - y.k)
        .map((x) => x.p);
    } catch {
      list = [];
    }
  }
  load();

  async function save(order) {
    msg = '';
    try {
      const r = await fetch('/api/settings', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ providerOrder: order }),
      });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      bad = false;
      msg = t('providers.settings.saved');
    } catch (e) {
      bad = true;
      msg = t('common.failed', { error: e.message || e });
    }
  }

  async function move(i, d, focus = false) {
    const j = i + d;
    if (j < 0 || j >= list.length) return;
    const l = list.slice();
    [l[i], l[j]] = [l[j], l[i]];
    list = l;
    custom = true;
    save(l.map((p) => p.id));
    if (focus) {
      if (moving === i) moving = j;
      await tick();
      rows[j]?.focus();
    }
  }

  function drop(to) {
    const from = dragI;
    dragI = overI = -1;
    if (from < 0 || from === to) return;
    const l = list.slice();
    l.splice(to, 0, l.splice(from, 1)[0]);
    list = l;
    custom = true;
    save(l.map((p) => p.id));
  }

  // TV: OK on a grip = move mode (Up/Down move the row, OK or Back = done); passing by with the D-pad
  // never reorders. Desktop: the arrows on a grip move it at once.
  function rowKey(e, i) {
    if (e.ctrlKey || e.metaKey) return;
    if (TV && moving === i && e.key === 'Escape') {
      e.preventDefault();
      moving = -1;
      return;
    }
    if (TV && moving !== i) return;
    if (e.key === 'ArrowUp' || e.key === 'ArrowDown') {
      e.preventDefault();
      move(i, e.key === 'ArrowUp' ? -1 : 1, true);
    }
  }

  async function reset() {
    custom = false;
    await save([]);
    load();
  }
</script>

<section aria-labelledby="prov-h">
  <h2 id="prov-h">{t('providers.settings.title')}</h2>
  <div class="row">
    <div class="lbl">
      <small>{t('providers.settings.hint')}</small>
      <small>{custom ? t('providers.settings.custom') : t('providers.settings.auto')}</small>
    </div>
    {#if list === null}
      <small>{t('common.loading')}</small>
    {:else if list.length < 2}
      <small>{list.length ? t('providers.settings.one') : t('providers.settings.empty')}</small>
    {:else}
      <ol aria-label={t('providers.settings.title')}>
        {#each list as p, i (p.id)}
          <!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
          <li
            class:moving={moving === i}
            draggable="true"
            class:drag={dragI === i}
            class:over={overI === i && dragI !== i}
            ondragstart={(e) => {
              dragI = i;
              e.dataTransfer.effectAllowed = 'move';
              e.dataTransfer.setData('text/plain', String(p.id));
            }}
            ondragover={(e) => {
              e.preventDefault();
              overI = i;
            }}
            ondragleave={() => overI === i && (overI = -1)}
            ondrop={(e) => {
              e.preventDefault();
              drop(i);
            }}
            ondragend={() => (dragI = overI = -1)}
          >
            <button
              bind:this={rows[i]}
              class="grip"
              aria-label={t('providers.settings.rowAria', { n: i + 1, name: p.name })}
              aria-pressed={TV ? moving === i : undefined}
              onclick={TV ? () => (moving = moving === i ? -1 : i) : undefined}
              onblur={TV ? () => requestAnimationFrame(() => moving >= 0 && document.activeElement !== rows[moving] && (moving = -1)) : undefined}
              onkeydown={(e) => rowKey(e, i)}>⋮⋮</button
            >
            <span class="n">{i + 1}</span>
            <b>{p.name}</b>
            <span class="grow"></span>
            <button class="btn" disabled={i === 0} onclick={() => move(i, -1)} aria-label={t('providers.settings.up', { name: p.name })}
              >↑</button
            >
            <button
              class="btn"
              disabled={i === list.length - 1}
              onclick={() => move(i, 1)}
              aria-label={t('providers.settings.down', { name: p.name })}>↓</button
            >
          </li>
        {/each}
      </ol>
      <div class="act">
        <small>{t(TV ? 'providers.settings.keysTv' : 'providers.settings.keys')}</small>
        <button class="btn" disabled={!custom} onclick={reset}>{t('providers.settings.reset')}</button>
      </div>
    {/if}
    {#if msg}<p class="msg" class:bad role="status">{msg}</p>{/if}
  </div>
</section>

<style>
  /* same look as Settings.svelte (scoped styles) */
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
  .lbl {
    display: flex;
    flex-direction: column;
    gap: 3px;
  }
  ol {
    list-style: none;
    margin: 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    gap: 6px;
  }
  li {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 6px 8px;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: var(--block);
    cursor: grab;
    min-width: 0;
  }
  li b {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    min-width: 0;
  }
  .grip:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 1px;
  }
  li.drag {
    opacity: 0.5;
  }
  li.over,
  li.moving {
    border-color: var(--accent);
  }
  li.moving {
    background: var(--accent-soft);
  }
  .grip {
    background: none;
    border: 0;
    border-radius: 6px;
    padding: 2px 4px;
    font: inherit;
    color: var(--muted);
    letter-spacing: -2px;
    cursor: grab;
  }
  .n {
    color: var(--muted);
    font-variant-numeric: tabular-nums;
    min-width: 1.2em;
  }
  .grow {
    flex: 1;
  }
  .act {
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 8px;
  }
  .btn {
    background: var(--block);
    border: 1px solid var(--border);
    color: var(--text);
    font: inherit;
    font-size: 0.85rem;
    padding: 4px 12px;
    border-radius: 8px;
    cursor: pointer;
  }
  .btn:hover:not(:disabled) {
    background: var(--block-hover);
  }
  .btn:disabled {
    opacity: 0.4;
    cursor: default;
  }
  .msg {
    margin: 0;
    font-size: 0.8rem;
    color: var(--muted);
  }
  .msg.bad {
    color: #ff8a80;
  }
  /* light theme (Settings > Layout > Theme): html.light */
  :global(html.light) .msg.bad {
    color: #bf2727;
  }

</style>
