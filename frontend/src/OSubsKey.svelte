<script>
  // dev114 (F6): Settings > Online subtitles (lazy chunk, strings 'osubs', admins, web only: TVs may not change
  // settings). The SubDL API key is write-only: GET /api/settings/osubs says only whether one is set, the field
  // never shows a stored key. Save = PUT {key}; Remove = PUT {key: ""}.
  import { t } from './i18n.svelte.js';

  let set = $state(null); // null while loading
  let val = $state('');
  let msg = $state('');
  let bad = $state(false);
  let busy = $state(false);

  async function load() {
    try {
      const r = await fetch('/api/settings/osubs', { cache: 'no-store' });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      set = !!(await r.json()).set;
    } catch (e) {
      set = false;
      bad = true;
      msg = t('common.failed', { error: e.message || e });
    }
  }
  load();

  async function save(key) {
    if (busy) return;
    key = key.trim();
    if (key && !/^[A-Za-z0-9_-]{8,128}$/.test(key)) {
      bad = true;
      msg = t('osubs.set.bad');
      return;
    }
    busy = true;
    try {
      const r = await fetch('/api/settings/osubs', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ key }),
      });
      if (!r.ok) throw new Error(r.status === 400 ? t('osubs.set.bad') : `HTTP ${r.status}`);
      set = !!(await r.json()).set;
      val = '';
      bad = false;
      msg = t('osubs.set.saved');
    } catch (e) {
      bad = true;
      msg = e.message?.startsWith('HTTP') ? t('common.failed', { error: e.message }) : e.message || String(e);
    } finally {
      busy = false;
    }
  }
</script>

<section aria-labelledby="osk-h">
  <h2 id="osk-h">{t('osubs.set.title')}</h2>
  <div class="row">
    <small>{t('osubs.set.hint')}</small>
    {#if set !== null}
      <p class="st" class:on={set}>{t(set ? 'osubs.set.isSet' : 'osubs.set.notSet')}</p>
      <form class="ctl" onsubmit={(e) => (e.preventDefault(), save(val))}>
        <input type="password" autocomplete="off" spellcheck="false" bind:value={val} maxlength="128"
          placeholder={t('osubs.set.placeholder')} aria-label={t('osubs.set.placeholder')} oninput={() => (msg = '')} />
        <button class="btn" type="submit" disabled={busy || !val.trim()}>{t('osubs.set.save')}</button>
        {#if set}<button class="btn" type="button" disabled={busy} onclick={() => save('')}>{t('osubs.set.clear')}</button>{/if}
      </form>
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
  p {
    margin: 0;
  }
  .st {
    font-size: 0.85rem;
    color: var(--muted);
  }
  .st.on {
    color: var(--text);
  }
  .ctl {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    align-items: center;
  }
  input {
    flex: 1 1 14em;
    min-width: 0;
    background: var(--surface);
    border: 1px solid var(--border);
    color: var(--text);
    font: inherit;
    font-size: 0.85rem;
    padding: 5px 8px;
    border-radius: 8px;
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
  .btn:focus-visible,
  input:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 1px;
  }
  .msg {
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
