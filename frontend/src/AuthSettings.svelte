<script>
  // Settings > Account: who is signed in (Dispatcharr account), Sign out, and the signed-in browsers
  // (own ones; a Dispatcharr admin sees everyone's) with per-browser sign out. The list loads only on "Show".
  import { t } from './i18n.svelte.js';
  import { who, signOut } from './session.js';
  import { agentLabel } from './login-core.js';

  let open = $state(false);
  let rows = $state(null); // null until loaded
  let busy = $state(false);
  let msg = $state('');
  let bad = $state(false);
  const others = $derived(rows ? rows.filter((r) => !r.current).length : 0);
  const all = $derived(!!(who.user?.admin && rows?.some((r) => r.user.toLowerCase() !== who.user.name.toLowerCase())));

  const fmt = (ts) => new Date(ts * 1000).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' });
  const agent = (ua) => agentLabel(ua) || t('login.unknownAgent');

  async function load() {
    try {
      const r = await fetch('/api/auth/sessions', { cache: 'no-store' });
      if (r.ok) rows = (await r.json()).sessions;
      else fail(r.status);
    } catch {
      fail(0);
    }
  }
  function fail(status) {
    bad = true;
    msg = status ? t('common.failedHttp', { status }) : t('common.unreachable');
  }
  function toggle() {
    open = !open;
    msg = '';
    if (open) load();
  }

  async function end(id) {
    if (busy) return;
    busy = true;
    msg = '';
    try {
      const r = await fetch(id == null ? '/api/auth/sessions' : `/api/auth/sessions/${id}`, { method: 'DELETE' });
      if (r.ok) {
        bad = false;
        if (id == null) msg = t('login.signedOutOthers', { n: (await r.json()).revoked });
        await load();
      } else fail(r.status);
    } catch {
      fail(0);
    }
    busy = false;
  }
</script>

<section>
  <h2>{t('login.account')}</h2>
  {#if who.enabled && who.user}
    <div class="row">
      <div class="lbl">
        <b>{t('login.signedInAs', { name: who.user.name })}</b>
        <small>{who.user.admin ? t('login.admin') : t('login.user')} · {who.remember ? t('login.rememberedHere') : t('login.sessionHere')}</small>
      </div>
      <div class="act"><button class="btn" onclick={signOut}>{t('login.signOut')}</button></div>
    </div>
    <div class="row">
      <div class="lbl">
        <b>{t('login.sessions')}</b><small>{all ? t('login.sessionsAll') : t('login.sessionsHint')}</small>
      </div>
      <div class="act">
        {#if open && others > 0}
          <button class="btn danger" disabled={busy} onclick={() => end(null)}>{t('login.signOutOthers')}</button>
        {/if}
        <button class="btn" aria-expanded={open} onclick={toggle}>{open ? t('login.hideSessions') : t('login.showSessions')}</button>
      </div>
      {#if open}
        {#if rows === null}
          <p class="note">{t('common.loading')}</p>
        {:else}
          <ul>
            {#each rows as r (r.id)}
              <li>
                <div class="lbl">
                  <b>{agent(r.agent)}{#if all} · {r.user}{/if}</b>
                  <small>{r.current ? t('login.thisBrowser') + ' · ' : ''}{r.remember ? t('login.remembered') : t('login.sessionOnly')} · {t('login.lastUsed', { seen: fmt(r.last_seen) })}</small>
                </div>
                <button class="btn" disabled={busy} onclick={() => (r.current ? signOut() : end(r.id))}>{t('login.signOut')}</button>
              </li>
            {/each}
          </ul>
        {/if}
      {/if}
      {#if msg}<span class="msg" class:bad>{msg}</span>{/if}
    </div>
  {:else}
    <div class="row">
      <div class="lbl"><small>{t('login.offHint')}</small></div>
    </div>
  {/if}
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
  .row + .row {
    border-top: 1px solid var(--border);
  }
  .lbl {
    display: flex;
    flex-direction: column;
    gap: 3px;
    min-width: 0;
    flex: 1 1 260px;
  }
  .lbl b {
    overflow-wrap: anywhere;
  }
  small {
    color: var(--muted);
    font-size: 0.8rem;
  }
  .act {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    justify-content: flex-end;
    gap: 6px 8px;
    max-width: 100%;
  }
  ul {
    flex-basis: 100%;
    list-style: none;
    margin: 0;
    padding: 0;
  }
  li {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 6px 12px;
    padding: 8px 0;
    border-top: 1px solid var(--border);
  }
  li .lbl {
    flex: 1 1 200px;
  }
  .note {
    flex-basis: 100%;
    margin: 0;
    color: var(--muted);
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
  .msg {
    flex-basis: 100%;
    text-align: right;
    font-size: 0.8rem;
    color: var(--muted);
  }
  .msg.bad {
    color: #ff8a80;
  }
  /* light theme (Settings > Layout > Theme): html.light */
  :global(html.light) .btn.danger,
  :global(html.light) .msg.bad {
    color: #bf2727;
  }

</style>
