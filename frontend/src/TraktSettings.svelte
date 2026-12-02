<script>
  // dev116 (F7): Settings > Trakt (lazy chunk, strings 'trakt'). Shown when an app key is set (P.trakt >= 1: link
  // part, web + TV) and to admins on the web (app part). Link = device code: POST /api/trakt/link -> code + URL, the
  // server polls Trakt; this box asks GET /api/trakt every POLL ms while a code is up (visible page only). App id /
  // secret are write-only (PUT /api/settings/trakt; the server never sends them back). dev117: the secret is optional
  // (public / PKCE Trakt app): Save needs the id only; an empty secret is sent as '' (= none). Focus never falls to body:
  // when a button goes away, the button that replaces it gets focus (link buttons are never disabled: a disabled
  // focused button drops focus to body on some engines; busy guards double presses instead).
  import { tick } from 'svelte';
  import { t } from './i18n.svelte.js';
  import { P } from './profiles.svelte.js';

  let { admin = false } = $props();
  const POLL = 3000;

  let st = $state(null); // GET /api/trakt: {app, linked, user, pending}
  let msg = $state('');
  let bad = $state(false);
  let busy = $state(false);
  let pollT = 0;
  let bLink = $state(null);
  let bCancel = $state(null);
  let bUnlink = $state(null);
  let hadFocus = false;

  const errText = (e) => (e === 'expired' ? t('trakt.expired') : e === 'denied' ? t('trakt.denied') : e === 'app' ? t('trakt.appBad') : t('trakt.down'));

  async function load() {
    try {
      const r = await fetch('/api/trakt', { cache: 'no-store' });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      set(await r.json());
    } catch (e) {
      bad = true;
      msg = r403(e) ? t('trakt.kid') : t('trakt.down');
    }
  }
  const r403 = (e) => String(e?.message).includes('403');

  async function set(j) {
    const was = st;
    hadFocus = [bLink, bCancel, bUnlink].includes(document.activeElement);
    st = j;
    P.trakt = !j.app ? 0 : j.linked ? 2 : 1;
    clearTimeout(pollT);
    if (j.pending && !j.pending.err) pollT = setTimeout(poll, POLL);
    if (j.pending?.err) ((bad = true), (msg = errText(j.pending.err)));
    if (hadFocus && (was?.linked !== j.linked || !!was?.pending !== !!j.pending)) {
      await tick();
      (j.linked ? bUnlink : j.pending && !j.pending.err ? bCancel : bLink)?.focus();
    }
  }
  function poll() {
    if (document.hidden) return (pollT = setTimeout(poll, POLL));
    load();
  }
  $effect(() => () => clearTimeout(pollT));
  if (P.trakt) load();

  async function act(method) {
    if (busy) return;
    busy = true;
    msg = '';
    bad = false;
    try {
      const r = await fetch('/api/trakt/link', { method });
      const j = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(j.error === 'app' ? t('trakt.appBad') : t('trakt.down'));
      await set(j);
    } catch (e) {
      bad = true;
      msg = e.message || String(e);
    } finally {
      busy = false;
    }
  }

  // ---------- app key (admins, web) ----------
  let cid = $state('');
  let sec = $state('');
  let amsg = $state('');
  let abad = $state(false);
  const OK = /^[A-Za-z0-9_-]{16,128}$/;
  async function saveApp(clear) {
    if (busy) return;
    const body = clear ? { id: '', secret: '' } : { id: cid.trim(), secret: sec.trim() };
    if (!clear && !(OK.test(body.id) && (!body.secret || OK.test(body.secret)))) {
      abad = true;
      amsg = t('trakt.app.bad');
      return;
    }
    busy = true;
    try {
      const r = await fetch('/api/settings/trakt', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      if (!r.ok) throw new Error(r.status === 400 ? t('trakt.app.bad') : t('common.failed', { error: `HTTP ${r.status}` }));
      const on = !!(await r.json()).set;
      cid = sec = '';
      abad = false;
      amsg = t('trakt.app.saved');
      if (on) await load();
      else ((st = null), (P.trakt = 0), clearTimeout(pollT));
    } catch (e) {
      abad = true;
      amsg = e.message || String(e);
    } finally {
      busy = false;
    }
  }
  const pend = $derived(st?.pending && !st.pending.err ? st.pending : null);
</script>

<section aria-labelledby="trk-h">
  <h2 id="trk-h">{t('trakt.title')}</h2>
  <div class="row">
    <small>{t('trakt.hint')}</small>
    {#if !P.trakt}
      <p class="st">{t('trakt.noApp')}</p>
    {:else if st}
      {#if st.linked}
        <p class="st on">{st.user ? t('trakt.linked', { user: st.user }) : t('trakt.linkedNoUser')}</p>
        <div class="ctl"><button class="btn" bind:this={bUnlink} onclick={() => act('DELETE')}>{t('trakt.unlink')}</button></div>
      {:else if pend}
        <p class="st">{t('trakt.step', { url: pend.url.replace(/^https:\/\//, '') })}</p>
        <p class="code" aria-live="polite">{pend.code}</p>
        <p class="st">{t('trakt.wait')}</p>
        <div class="ctl"><button class="btn" bind:this={bCancel} onclick={() => act('DELETE')}>{t('trakt.cancel')}</button></div>
      {:else}
        <div class="ctl"><button class="btn" bind:this={bLink} onclick={() => act('POST')}>{t('trakt.link')}</button></div>
      {/if}
    {/if}
    {#if msg}<p class="msg" class:bad role="status">{msg}</p>{/if}
  </div>
  {#if admin}
    <div class="row app">
      <h3>{t('trakt.app.title')}</h3>
      <small>{t('trakt.app.hint')}</small>
      <p class="st" class:on={P.trakt > 0}>{t(P.trakt > 0 ? 'trakt.app.isSet' : 'trakt.app.notSet')}</p>
      <form class="ctl" onsubmit={(e) => (e.preventDefault(), saveApp(false))}>
        <input type="password" autocomplete="off" spellcheck="false" bind:value={cid} maxlength="128"
          placeholder={t('trakt.app.id')} aria-label={t('trakt.app.id')} oninput={() => (amsg = '')} />
        <input type="password" autocomplete="off" spellcheck="false" bind:value={sec} maxlength="128"
          placeholder={t('trakt.app.secret')} aria-label={t('trakt.app.secret')} oninput={() => (amsg = '')} />
        <button class="btn" type="submit" disabled={busy || !cid.trim()}>{t('trakt.app.save')}</button>
        {#if P.trakt > 0}<button class="btn" type="button" disabled={busy} onclick={() => saveApp(true)}>{t('trakt.app.clear')}</button>{/if}
      </form>
      {#if P.trakt > 0}<small>{t('trakt.app.warn')}</small>{/if}
      {#if amsg}<p class="msg" class:bad={abad} role="status">{amsg}</p>{/if}
    </div>
  {/if}
</section>

<style>
  /* same look as OSubsKey.svelte / Settings.svelte (scoped styles) */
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
  h3 {
    margin: 0;
    font-size: 0.85rem;
    font-weight: 600;
  }
  .row {
    display: flex;
    flex-direction: column;
    gap: 8px;
    padding: 8px 0 12px;
  }
  .row.app {
    border-top: 1px solid var(--border);
    padding-top: 12px;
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
  .code {
    font-size: 1.8rem;
    font-weight: 700;
    letter-spacing: 0.15em;
    font-variant-numeric: tabular-nums;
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
