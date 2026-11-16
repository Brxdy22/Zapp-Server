<script>
  // Settings > Hidden channels (lazy chunk): what this profile hid from the guide (hold OK / right-click a
  // channel: Hide channel / Hide group) and Unhide for each. One GET on open, one DELETE per unhide; the
  // channel list reloads after it (the guide, rails, search show it again).
  import { t } from './i18n.svelte.js';
  import { reloadChannels } from './data.svelte.js';

  let d = $state(null); // {channels, groups, gone} or null while loading
  let err = $state(false);
  fetch('/api/hidden')
    .then((r) => (r.ok ? r.json() : Promise.reject()))
    .then((x) => (d = x))
    .catch(() => ((err = true), (d = { channels: [], groups: [], gone: 0 })));

  async function unhide(kind, id) {
    try {
      const r = await fetch(`/api/hidden/${kind}/${id}`, { method: 'DELETE' });
      if (!r.ok) throw 0;
      d = kind === 'channel' ? { ...d, channels: d.channels.filter((c) => c.id !== id) } : { ...d, groups: d.groups.filter((g) => g.id !== id) };
      reloadChannels();
    } catch {
      err = true;
    }
  }
  const hideImg = (e) => (e.currentTarget.style.visibility = 'hidden');
</script>

<section aria-labelledby="hid-h">
  <h2 id="hid-h">{t('hiddenset.title')}</h2>
  <div class="row">
    <small>{t('hiddenset.hint')}</small>
    {#if d === null}
      <small>{t('common.loading')}</small>
    {:else if !d.channels.length && !d.groups.length}
      <small>{t('hiddenset.none')}</small>
    {:else}
      <ul>
        {#each d.groups as g (`g${g.id}`)}
          <li>
            <span class="nm"><b>{g.name}</b> <small>{t('hiddenset.group', { n: g.count })}</small></span>
            <button onclick={() => unhide('group', g.id)}>{t('hiddenset.unhide')}</button>
          </li>
        {/each}
        {#each d.channels as c (`c${c.id}`)}
          <li>
            <span class="nm">
              {#if c.logo_id}<img src={`/api/logo/${c.logo_id}`} alt="" loading="lazy" decoding="async" onerror={hideImg} />{/if}
              {#if c.number != null}<small>{c.number}</small>{/if}
              {c.name}
            </span>
            <button onclick={() => unhide('channel', c.id)}>{t('hiddenset.unhide')}</button>
          </li>
        {/each}
      </ul>
    {/if}
    {#if d?.gone}<small>{t('hiddenset.gone', { n: d.gone })}</small>{/if}
    {#if err}<small class="bad" role="alert">{t('hiddenset.err')}</small>{/if}
  </div>
</section>

<style>
  section {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    padding: 4px 16px;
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
  ul {
    list-style: none;
    margin: 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    gap: 4px;
  }
  li {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding: 4px 0;
    border-bottom: 1px solid var(--border);
  }
  .nm {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  img {
    width: 28px;
    height: 20px;
    object-fit: contain;
    flex: none;
  }
  button {
    flex: none;
    width: auto;
    padding: 4px 12px;
    font: inherit;
    color: var(--text);
    background: var(--bg);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    cursor: pointer;
  }
  small {
    color: var(--muted);
  }
  .bad {
    color: var(--danger, #e66);
  }
</style>
