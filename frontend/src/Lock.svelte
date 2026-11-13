<script>
  // PIN lock screen (lazy chunk, mounted by main.js instead of the app while locked).
  // Success reloads the page so the app boots fresh with the session cookie (preloads included).
  import { t } from './i18n.svelte.js';

  let pin = $state('');
  let err = $state('');
  let busy = $state(false);
  let wait = $state(0);
  let tick = 0;
  let box;

  $effect(() => {
    box?.focus();
    return () => clearInterval(tick);
  });

  function countdown(s) {
    wait = s;
    clearInterval(tick);
    tick = setInterval(() => {
      if (--wait <= 0) {
        clearInterval(tick);
        err = '';
        box?.focus();
      }
    }, 1000);
  }

  async function submit(e) {
    e.preventDefault();
    if (busy || wait > 0 || pin.length < 4) return;
    busy = true;
    err = '';
    try {
      const r = await fetch('/api/auth/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ pin }),
      });
      if (r.ok) return location.reload();
      const d = await r.json().catch(() => ({}));
      pin = '';
      if (r.status === 429) {
        err = t('lock.tooMany');
        countdown(d.wait || 5);
      } else err = t('lock.wrong');
    } catch {
      err = t('lock.unreachable');
    }
    busy = false;
    box?.focus();
  }
</script>

<main>
  <form onsubmit={submit}>
    <svg viewBox="0 0 24 24" width="40" height="40" aria-hidden="true">
      <path
        fill="currentColor"
        d="M12 1a5 5 0 0 0-5 5v3H6a2 2 0 0 0-2 2v10a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V11a2 2 0 0 0-2-2h-1V6a5 5 0 0 0-5-5zm-3 8V6a3 3 0 0 1 6 0v3H9zm3 4a2 2 0 0 1 1 3.7V19h-2v-2.3A2 2 0 0 1 12 13z"
      />
    </svg>
    <h1>{t('lock.title')}</h1>
    <label for="pin">{t('lock.enter')}</label>
    <input
      id="pin"
      bind:this={box}
      bind:value={pin}
      oninput={() => (pin = pin.replace(/\D/g, '').slice(0, 12))}
      type="password"
      inputmode="numeric"
      autocomplete="current-password"
      maxlength="12"
      disabled={wait > 0}
    />
    <button type="submit" disabled={busy || wait > 0 || pin.length < 4}>{busy ? t('lock.checking') : t('lock.unlock')}</button>
    <p class="err" role="alert">{err}{wait > 0 ? t('common.tryAgainIn', { s: wait }) : ''}</p>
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
    min-height: 100vh;
    min-height: 100dvh;
    display: grid;
    place-items: center;
    padding: 16px;
    box-sizing: border-box;
  }
  form {
    width: 100%;
    max-width: 320px;
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 12px;
    background: #181b20;
    border: 1px solid #2b3038;
    border-radius: 12px;
    padding: 28px 20px 16px;
    box-sizing: border-box;
  }
  svg {
    color: #4cc3ff;
  }
  h1 {
    margin: 0;
    font-size: 1.25rem;
  }
  label {
    color: #9aa0a8;
    font-size: 0.85rem;
  }
  input {
    width: 100%;
    box-sizing: border-box;
    font: inherit;
    font-size: 1.4rem;
    letter-spacing: 0.3em;
    text-align: center;
    padding: 10px;
    border-radius: 8px;
    border: 1px solid #2b3038;
    background: #262b32;
    color: inherit;
  }
  input:focus {
    outline: 2px solid #4cc3ff;
    outline-offset: 1px;
  }
  button {
    width: 100%;
    font: inherit;
    font-weight: 600;
    padding: 10px;
    border: 0;
    border-radius: 8px;
    background: #4cc3ff;
    color: #06202e;
    cursor: pointer;
  }
  button:disabled {
    opacity: 0.5;
    cursor: default;
  }
  .err {
    min-height: 1.2em;
    margin: 0;
    font-size: 0.85rem;
    color: #ff8a80;
  }
  @media (prefers-color-scheme: light) {
    :global(body) {
      background: #f4f5f7;
      color: #15181c;
      color-scheme: light;
    }
    form {
      background: #fff;
      border-color: #d9dde3;
    }
    input {
      background: #e9ecf1;
      border-color: #d9dde3;
    }
    label {
      color: #5c636d;
    }
    svg {
      color: #0077b3;
    }
    button {
      background: #0077b3;
      color: #fff;
    }
    .err {
      color: #c62828;
    }
  }
</style>
