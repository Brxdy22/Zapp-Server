<script>
  // Settings lock (lazy chunk, only while the lock is on): the PIN pad first, then Settings. The server keeps
  // the pass 10 min for this session (kids.py PASS_TTL); this tab remembers it a little less (sessionStorage).
  import PinPad from './PinPad.svelte';
  import { pinPost } from './pin-core.js';
  import { t } from './i18n.svelte.js';

  const until = () => {
    try {
      return Number(sessionStorage.getItem('zapp.sl')) || 0;
    } catch {
      return 0;
    }
  };
  let open = $state(until() > Date.now());

  async function check(pin) {
    const a = await pinPost('/api/profiles/pin/check', { pin });
    if (a.ok) {
      try {
        sessionStorage.setItem('zapp.sl', String(Date.now() + 590000));
      } catch {}
    }
    return a;
  }
  function close(ok) {
    if (ok) open = true;
    else if (history.length > 1) history.back();
    else location.hash = '#/live';
  }
</script>

{#if open}
  {#await import('./Settings.svelte') then M}<M.default />{/await}
{:else}
  <h1 class="sr-only">{t('settings.title')}</h1>
  <PinPad tkey="settingsTitle" {check} onclose={close} refocus={false} />
{/if}
