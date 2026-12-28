<script>
  // Server tab, disk box: VOD cache used / free + clear (two presses). Asked once when the box shows.
  import { t } from './i18n.svelte.js';

  let c = $state.raw(null);
  let sure = $state(false);
  let msg = $state('');

  const load = async (method = 'GET') => {
    try {
      const r = await fetch('/api/vod/cache', { method });
      if (r.ok) (c = await r.json()), (msg = '');
      else if (method !== 'GET') msg = t('dash.cacheNo');
    } catch {
      /* offline */
    }
  };
  load();

  function clear() {
    if (!sure) return (sure = true);
    sure = false;
    load('DELETE');
  }
</script>

{#if c?.enabled}
  <p class="muted small">{t('dash.cacheLine', { used: c.used_gb, cap: c.cap_gb, files: c.files, free: c.free_gb })}</p>
  <button onclick={clear} onblur={() => (sure = false)}>{t(sure ? 'dash.cacheSure' : 'dash.cacheClear')}</button>
  {#if msg}<p class="muted small" role="status">{msg}</p>{/if}
{/if}
