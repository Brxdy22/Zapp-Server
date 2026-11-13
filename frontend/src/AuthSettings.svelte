<script>
  // Settings > Security: optional PIN lock (off by default). Turning off or changing needs the current PIN.
  // Status is fetched once when the Settings tab opens; nothing runs elsewhere.
  import { t } from './i18n.svelte.js';

  let on = $state(null); // null until /api/auth/status answers
  let mode = $state(''); // '' | 'on' | 'change' | 'off'
  let cur = $state('');
  let pin = $state('');
  let pin2 = $state('');
  let busy = $state(false);
  let msg = $state('');
  let bad = $state(false);

  $effect(() => {
    fetch('/api/auth/status', { cache: 'no-store' })
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => d && (on = d.enabled))
      .catch(() => {});
  });

  const digits = (v) => v.replace(/\D/g, '').slice(0, 12);
  function open(m) {
    mode = m;
    cur = pin = pin2 = '';
    msg = '';
  }
  const ready = $derived(
    (mode === 'off' || (pin.length >= 4 && pin === pin2)) && (mode === 'on' || cur.length >= 4)
  );

  async function save(e) {
    e.preventDefault();
    if (!ready || busy) return;
    busy = true;
    msg = '';
    try {
      const r = await fetch('/api/auth/pin', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ pin: mode === 'off' ? null : pin, current: cur || undefined }),
      });
      const d = await r.json().catch(() => ({}));
      if (r.ok) {
        bad = false;
        msg = t({ on: 'auth.doneOn', change: 'auth.doneChange', off: 'auth.doneOff' }[mode]);
        on = d.enabled;
        mode = '';
      } else {
        bad = true;
        msg = r.status === 429 ? t('auth.tooMany', { s: d.wait || 5 }) : d.error || t('common.failedHttp', { status: r.status });
      }
    } catch {
      bad = true;
      msg = t('common.unreachable');
    }
    cur = pin = pin2 = '';
    busy = false;
  }

  async function lock() {
    await fetch('/api/auth/logout', { method: 'POST' }).catch(() => {});
    location.reload();
  }
</script>

<section>
  <h2>{t('auth.title')}</h2>
  <div class="row">
    <div class="lbl">
      <b>{t('auth.pinLock')}</b><small
        >{on === null ? t('common.loading') : on ? t('auth.onHint') : t('auth.offHint')}</small
      >
    </div>
    {#if on !== null}
      <div class="act">
        {#if on}
          <button class="btn" onclick={lock}>{t('auth.lockNow')}</button>
          <button class="btn" class:sel={mode === 'change'} onclick={() => open(mode === 'change' ? '' : 'change')}>{t('auth.change')}</button>
          <button class="btn danger" class:sel={mode === 'off'} onclick={() => open(mode === 'off' ? '' : 'off')}>{t('auth.turnOff')}</button>
        {:else}
          <button class="btn" class:sel={mode === 'on'} onclick={() => open(mode === 'on' ? '' : 'on')}>{t('auth.turnOn')}</button>
        {/if}
      </div>
    {/if}
    {#if mode}
      <form onsubmit={save}>
        {#if mode !== 'on'}
          <input type="password" inputmode="numeric" autocomplete="current-password" placeholder={t('auth.current')}
            aria-label={t('auth.current')} maxlength="12" bind:value={cur} oninput={() => (cur = digits(cur))} />
        {/if}
        {#if mode !== 'off'}
          <input type="password" inputmode="numeric" autocomplete="new-password" placeholder={t('auth.newPlaceholder')}
            aria-label={t('auth.new')} maxlength="12" bind:value={pin} oninput={() => (pin = digits(pin))} />
          <input type="password" inputmode="numeric" autocomplete="new-password" placeholder={t('auth.repeat')}
            aria-label={t('auth.repeat')} maxlength="12" bind:value={pin2} oninput={() => (pin2 = digits(pin2))} />
        {/if}
        <button class="btn" class:danger={mode === 'off'} type="submit" disabled={!ready || busy}>
          {busy ? t('common.working') : mode === 'off' ? t('auth.turnOffLock') : t('auth.save')}
        </button>
        <button class="btn" type="button" onclick={() => open('')}>{t('common.cancel')}</button>
      </form>
    {/if}
    {#if msg}<span class="msg" class:bad>{msg}</span>{/if}
  </div>
</section>

<style>
  /* same look as Settings.svelte (its styles are scoped) */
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
  .act,
  form {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    justify-content: flex-end;
    gap: 6px 8px;
    max-width: 100%;
  }
  form {
    flex-basis: 100%;
  }
  input {
    font: inherit;
    font-size: 0.85rem;
    padding: 6px 10px;
    border-radius: 8px;
    border: 1px solid var(--border);
    background: var(--block);
    color: var(--text);
    width: 11em;
    max-width: 100%;
    box-sizing: border-box;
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
  .btn.sel {
    border-color: var(--accent);
  }
  .btn:disabled {
    opacity: 0.5;
    cursor: default;
  }
  .btn.danger {
    color: #ff8a80;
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
