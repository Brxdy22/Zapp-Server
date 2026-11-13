<script>
  // Settings > Backup / restore: export = plain download link (the server sends the file), import = pick a file,
  // server preview (dry run: validation + counts), merge / replace, confirm, then one atomic import + reload.
  import { t, tp, locale } from './i18n.svelte.js';

  const KEYS = ['favourites', 'watchlater', 'liked', 'resume', 'settings', 'layouts'];
  let file = $state(null); // raw text of the picked file
  let prev = $state(null); // dry-run answer
  let mode = $state('merge');
  let arm = $state(false); // replace: second click
  let busy = $state(false);
  let msg = $state('');
  let bad = $state(false);
  let input;

  function reset() {
    file = prev = null;
    arm = busy = false;
    mode = 'merge';
    if (input) input.value = '';
  }

  async function send(dry) {
    const r = await fetch(`/api/state/import?mode=${mode}${dry ? '&dry=1' : ''}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: file,
    });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw Object.assign(new Error(d.error || r.status), { bad: r.status === 400 });
    return d;
  }

  async function pick(e) {
    const f = e.currentTarget.files && e.currentTarget.files[0];
    msg = '';
    bad = false;
    prev = null;
    if (!f) return;
    try {
      file = await f.text();
      prev = await send(true);
    } catch (err) {
      bad = true;
      msg = err.bad ? t('settings.data.state.bad') : t('settings.data.state.failed', { error: err.message });
      reset();
    }
  }

  async function go() {
    if (mode === 'replace' && !arm) return (arm = true);
    busy = true;
    try {
      await send(false);
      msg = t('settings.data.state.done');
      bad = false;
      setTimeout(() => location.reload(), 700); // every store re-reads the new data
    } catch (err) {
      bad = true;
      msg = t('settings.data.state.failed', { error: err.message });
      busy = arm = false;
    }
  }

  const when = (s) => (s ? new Date(s * 1000).toLocaleString(locale()) : '?');
</script>

<section>
  <h2>{t('settings.data.state.title')}</h2>
  <div class="row">
    <div class="lbl"><b>{t('settings.data.state.export')}</b><small>{t('settings.data.state.exportHint')}</small></div>
    <a class="btn" href="/api/state/export" download>{t('settings.data.state.export')}</a>
  </div>
  <div class="row">
    <div class="lbl"><b>{t('settings.data.state.import')}</b><small>{t('settings.data.state.importHint')}</small></div>
    <label class="btn" class:dis={busy}>
      {t('settings.data.state.import')}
      <input bind:this={input} type="file" accept="application/json,.json" disabled={busy} onchange={pick} />
    </label>
    {#if prev}
      <div class="prev">
        <small>{t('settings.data.state.preview', { date: when(prev.exported), version: prev.zapp || '?' })}</small>
        <ul>
          {#each KEYS as k (k)}<li>{tp(`settings.data.state.counts.${k}`, prev.counts[k] || 0)}</li>{/each}
        </ul>
        <div class="seg" role="radiogroup" aria-label={t('settings.data.state.mode')}>
          {#each ['merge', 'replace'] as m (m)}
            <button role="radio" aria-checked={mode === m} class:on={mode === m} disabled={busy}
              onclick={() => ((mode = m), (arm = false))}>{t(`settings.data.state.${m}`)}</button>
          {/each}
        </div>
        <div class="act">
          {#if arm}<span class="sure">{t('settings.data.state.confirmReplace')}</span>{/if}
          <button class="btn" class:danger={mode === 'replace'} disabled={busy} onclick={go}>
            {busy ? t('settings.data.state.importing') : t('settings.data.state.confirm')}
          </button>
          <button class="btn" disabled={busy} onclick={reset}>{t('settings.data.state.cancel')}</button>
        </div>
      </div>
    {/if}
    {#if msg}<span class="msg" class:bad>{msg}</span>{/if}
  </div>
</section>

<style>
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
  .btn {
    background: var(--block);
    border: 1px solid var(--border);
    color: var(--text);
    font: inherit;
    font-size: 0.85rem;
    padding: 6px 14px;
    border-radius: 8px;
    cursor: pointer;
    text-decoration: none;
  }
  .btn:hover:not(:disabled) {
    background: var(--block-hover);
  }
  .btn:disabled,
  .btn.dis {
    opacity: 0.5;
    cursor: default;
  }
  .btn.danger,
  .msg.bad {
    color: #ff8a80;
  }
  label.btn {
    position: relative;
  }
  label.btn:focus-within {
    outline: 2px solid var(--accent, #4c8dff);
    outline-offset: 2px;
  }
  input[type='file'] {
    position: absolute;
    inset: 0;
    opacity: 0;
    width: 100%;
    cursor: pointer;
  }
  .prev {
    flex-basis: 100%;
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  ul {
    margin: 0;
    padding-left: 18px;
    font-size: 0.85rem;
  }
  .seg {
    display: inline-flex;
    flex-wrap: wrap;
    align-self: flex-start;
    border: 1px solid var(--border);
    border-radius: 8px;
    overflow: hidden;
    max-width: 100%;
  }
  .seg button {
    background: none;
    border: 0;
    border-left: 1px solid var(--border);
    color: var(--text);
    font: inherit;
    font-size: 0.85rem;
    padding: 6px 12px;
    cursor: pointer;
  }
  .seg button:first-child {
    border-left: 0;
  }
  .seg button.on {
    background: var(--accent);
    color: var(--on-accent);
    font-weight: 600;
  }
  .act {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    justify-content: flex-end;
    gap: 6px 8px;
  }
  .sure {
    font-size: 0.85rem;
  }
  .msg {
    flex-basis: 100%;
    text-align: right;
    font-size: 0.8rem;
    color: var(--muted);
  }
  @media (prefers-color-scheme: light) {
    .btn.danger,
    .msg.bad {
      color: #c62828;
    }
  }
</style>
