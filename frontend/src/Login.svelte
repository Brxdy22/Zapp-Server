<script>
  // Sign-in page (lazy chunk, mounted by main.js instead of the app while signed out). Checks the
  // username + password against Dispatcharr (via /api/auth/login); Zapp keeps neither. Success reloads the
  // page so the app boots fresh with the session cookie (preloads included).
  import { t } from './i18n.svelte.js';
  import { prefer } from './profiles.svelte.js';
  import { errKey, waitOf } from './login-core.js';

  let user = $state('');
  let pw = $state('');
  let remember = $state(false);
  let show = $state(false);
  let err = $state('');
  let busy = $state(false);
  let wait = $state(0);
  let tick = 0;
  let uBox, pBox;
  const pairing = location.hash.startsWith('#/pair');

  $effect(() => {
    uBox?.focus(); // runs once: nothing reactive is read here
    return () => clearInterval(tick);
  });

  function countdown(s) {
    wait = s;
    clearInterval(tick);
    tick = setInterval(() => {
      if (--wait <= 0) {
        clearInterval(tick);
        err = '';
        pBox?.focus();
      }
    }, 1000);
  }

  async function submit(e) {
    e.preventDefault();
    if (busy || wait > 0 || !user.trim() || !pw) return;
    busy = true;
    err = '';
    try {
      const r = await fetch('/api/auth/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ username: user.trim(), password: pw, remember }),
      });
      const d = await r.json().catch(() => ({}));
      if (r.ok) {
        pw = '';
        prefer(d.profile);
        return location.reload();
      }
      if (r.status === 429) {
        err = t('login.tooMany');
        countdown(waitOf(d, r.headers.get('retry-after')));
      } else err = t(errKey(r.status, d.code));
      if (r.status === 401) pw = '';
    } catch {
      err = t('login.offline');
    }
    busy = false;
    pBox?.focus();
  }
</script>

<main>
  <form onsubmit={submit} novalidate>
    <svg class="logo" viewBox="0 0 24 24" width="40" height="40" aria-hidden="true">
      <path fill="currentColor" d="M13 2 4 14h6l-1 8 9-12h-6l1-8z" />
    </svg>
    <h1>{t('login.title')}</h1>
    <p class="sub">{pairing ? t('login.pairHint') : t('login.subtitle')}</p>

    <label for="lg-user">{t('login.username')}</label>
    <input id="lg-user" bind:this={uBox} bind:value={user} type="text" name="username" autocomplete="username"
      autocapitalize="none" autocorrect="off" spellcheck="false" maxlength="150" required disabled={wait > 0} />

    <label for="lg-pw">{t('login.password')}</label>
    <div class="pw">
      <input id="lg-pw" bind:this={pBox} bind:value={pw} type={show ? 'text' : 'password'} name="password"
        autocomplete="current-password" maxlength="1024" required disabled={wait > 0} />
      <button type="button" class="eye" aria-pressed={show} aria-label={show ? t('login.hide') : t('login.show')}
        title={show ? t('login.hide') : t('login.show')} onclick={() => ((show = !show), pBox?.focus())}>
        <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true">
          <path fill="currentColor" d="M12 5C6.5 5 2.7 9.3 1.5 12c1.2 2.7 5 7 10.5 7s9.3-4.3 10.5-7C21.3 9.3 17.5 5 12 5zm0 11a4 4 0 1 1 0-8 4 4 0 0 1 0 8zm0-2a2 2 0 1 0 0-4 2 2 0 0 0 0 4z" />
          {#if show}<path stroke="currentColor" stroke-width="2" d="M3 3l18 18" />{/if}
        </svg>
      </button>
    </div>

    <label class="rem">
      <input type="checkbox" bind:checked={remember} />
      <span><b>{t('login.remember')}</b><small>{t('login.rememberHint')}</small></span>
    </label>

    <button class="go" type="submit" disabled={busy || wait > 0 || !user.trim() || !pw}>
      {busy ? t('login.checking') : t('login.signIn')}
    </button>
    <p class="err" role="alert" aria-live="assertive">{err}{wait > 0 ? t('common.tryAgainIn', { s: wait }) : ''}</p>
  </form>
</main>

<style>
  :global(body) {
    margin: 0;
    font-family: system-ui, sans-serif;
    background: #0f1114;
    color: #e8eaed;
    color-scheme: dark;
  }
  main {
    --card: #181b20;
    --line: #2b3038;
    --field: #262b32;
    --muted: #9aa0a8;
    --accent: #4cc3ff;
    --on-accent: #06202e;
    --bad: #ff8a80;
    min-height: 100vh;
    min-height: 100dvh;
    display: grid;
    place-items: center;
    padding: 16px;
    box-sizing: border-box;
  }
  form {
    width: 100%;
    max-width: 360px;
    display: flex;
    flex-direction: column;
    gap: 6px;
    background: var(--card);
    border: 1px solid var(--line);
    border-radius: 14px;
    padding: 28px 22px 14px;
    box-sizing: border-box;
  }
  .logo {
    color: var(--accent);
    align-self: center;
  }
  h1 {
    margin: 6px 0 0;
    font-size: 1.3rem;
    text-align: center;
  }
  .sub {
    margin: 0 0 12px;
    text-align: center;
    color: var(--muted);
    font-size: 0.9rem;
  }
  label {
    color: var(--muted);
    font-size: 0.85rem;
    margin-top: 6px;
  }
  input:not([type='checkbox']) {
    width: 100%;
    box-sizing: border-box;
    font: inherit;
    font-size: 1rem; /* 16px: no zoom-on-focus on iOS */
    padding: 10px 12px;
    border-radius: 8px;
    border: 1px solid var(--line);
    background: var(--field);
    color: inherit;
  }
  input:focus-visible,
  button:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 1px;
  }
  .pw {
    position: relative;
  }
  .pw input {
    padding-right: 44px;
  }
  .eye {
    position: absolute;
    top: 0;
    right: 0;
    height: 100%;
    width: 42px;
    display: grid;
    place-items: center;
    background: none;
    border: 0;
    border-radius: 0 8px 8px 0;
    color: var(--muted);
    cursor: pointer;
  }
  .eye:hover {
    color: inherit;
  }
  .rem {
    display: flex;
    align-items: flex-start;
    gap: 10px;
    margin: 12px 0 6px;
    color: inherit;
    cursor: pointer;
  }
  .rem input {
    width: 18px;
    height: 18px;
    margin: 1px 0 0;
    accent-color: var(--accent);
    flex: none;
  }
  .rem span {
    display: flex;
    flex-direction: column;
    gap: 2px;
  }
  .rem b {
    font-weight: 600;
    font-size: 0.92rem;
  }
  .rem small {
    color: var(--muted);
    font-size: 0.8rem;
  }
  .go {
    width: 100%;
    font: inherit;
    font-weight: 600;
    padding: 11px;
    margin-top: 6px;
    border: 0;
    border-radius: 8px;
    background: var(--accent);
    color: var(--on-accent);
    cursor: pointer;
  }
  .go:disabled {
    opacity: 0.5;
    cursor: default;
  }
  .err {
    min-height: 1.3em;
    margin: 6px 0 0;
    font-size: 0.85rem;
    text-align: center;
    color: var(--bad);
  }
  /* light theme (Settings > Layout > Theme): html.light */
  :global(html.light body) {
    background: #f4f5f7;
    color: #15181c;
    color-scheme: light;
  }
  :global(html.light) main {
    --card: #fff;
    --line: #d9dde3;
    --field: #e9ecf1;
    --muted: #5c636d;
    --accent: #00699e;
    --on-accent: #fff;
    --bad: #bf2727;
  }

  @media (min-width: 900px) {
    form {
      padding: 34px 30px 18px;
    }
  }
</style>
