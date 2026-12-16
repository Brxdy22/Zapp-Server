<script>
  // Settings > TVs and updates (lazy chunk, 1.1-dev11). Admins, web only, never kids (Settings.svelte gates the whole
  // group). One card: a status line, then 3 tabs: TVs (Devices.svelte: pair + list + per-TV updates), App updates
  // (TvAppSettings.svelte: stored APK, upload, GitHub, approval, schedule) and ADB helper (HelperSettings.svelte).
  // The pane contents come from Settings.svelte as snippets (their gates stay there). A pane mounts the first time its
  // tab opens and then stays (hidden), so nothing reloads on a tab switch; each pane keeps its own polling rules
  // (Devices: only while an update runs and the page is shown; helper: only while its card is on screen).
  // Status line: from the Devices pane's 'zapp:devices' events, or ONE GET /api/devices when the first open tab is
  // not TVs (and again after 'zapp:tvapp' while the TVs pane was never opened). No timers here.
  import { tick } from 'svelte';
  import { t, tp, locale } from './i18n.svelte.js';
  import { TABS, TAB_KEY, tabFrom, tabKey, statusOf, statusKeys, fmtWall } from './tvs.js';

  let { dev, app, helper } = $props();
  const ss = {
    get: () => {
      try {
        return sessionStorage.getItem(TAB_KEY);
      } catch {
        return null;
      }
    },
    set: (v) => {
      try {
        sessionStorage.setItem(TAB_KEY, v);
      } catch {}
    },
  };
  let tab = $state(tabFrom(ss.get()));
  let opened = $state({ [tabFrom(ss.get())]: true });
  let st = $state(null);
  const btn = {};

  function pick(k, focus = false) {
    tab = k;
    opened[k] = true;
    ss.set(k);
    if (focus) tick().then(() => btn[k]?.focus());
  }
  function onkey(e, i) {
    const n = tabKey(e.key, i, TABS.length);
    if (n < 0) return;
    e.preventDefault();
    pick(TABS[n], true);
  }

  async function summary() {
    try {
      const r = await fetch('/api/devices', { cache: 'no-store' });
      if (r.ok) st = statusOf(await r.json(), st);
    } catch {}
  }

  $effect(() => {
    const onDev = (e) => (st = statusOf(e.detail, st));
    const onApp = () => !opened.tvs && summary(); // the Devices pane reloads itself and sends an event
    const onSched = (e) => st && (st = { ...st, next: e.detail?.next_run ?? null });
    window.addEventListener('zapp:devices', onDev);
    window.addEventListener('zapp:tvapp', onApp);
    window.addEventListener('zapp:tvsched', onSched);
    if (!opened.tvs) summary();
    return () => {
      window.removeEventListener('zapp:devices', onDev);
      window.removeEventListener('zapp:tvapp', onApp);
      window.removeEventListener('zapp:tvsched', onSched);
    };
  });

  const line = $derived(
    st
      ? statusKeys(st, (nr) => fmtWall(nr, locale()))
          .map(([k, p]) => (k === 'settings.tvs.st.tvs' ? tp(k, p.count) : t(k, p)))
          .join(', ')
      : t('common.loading'),
  );
</script>

<section class="tvs" aria-label={t('settings.tvs.aria')}>
  <p class="st" role="status">{line}</p>
  <div class="tabs" role="tablist" aria-label={t('settings.tvs.tabsAria')}>
    {#each TABS as k, i (k)}
      <button type="button" role="tab" id="tvs-tab-{k}" aria-controls="tvs-pane-{k}" aria-selected={tab === k}
        tabindex={tab === k ? 0 : -1} bind:this={btn[k]} onclick={() => pick(k)} onkeydown={(e) => onkey(e, i)}>{t(`settings.tvs.tab.${k}`)}</button>
    {/each}
  </div>
  {#each TABS as k (k)}
    <div class="pane" role="tabpanel" id="tvs-pane-{k}" aria-labelledby="tvs-tab-{k}" hidden={tab !== k}>
      {#if opened[k]}{#if k === 'tvs'}{@render dev?.()}{:else if k === 'app'}{@render app?.()}{:else}{@render helper?.()}{/if}{/if}
    </div>
  {/each}
</section>

<style>
  /* same card look as the other Settings sections; panes add no card of their own */
  section {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    padding: 4px 16px 8px;
    margin-bottom: 18px;
  }
  .st {
    margin: 12px 0 10px;
    font-size: 0.85rem;
    color: var(--muted);
  }
  .tabs {
    display: flex;
    flex-wrap: wrap;
    gap: 4px;
    border-bottom: 1px solid var(--divider);
  }
  .tabs button {
    background: none;
    border: 0;
    border-bottom: 2px solid transparent;
    color: var(--muted);
    font: inherit;
    font-size: 0.9rem;
    padding: 8px 12px;
    margin-bottom: -1px;
    cursor: pointer;
  }
  .tabs button:hover {
    color: var(--text);
  }
  .tabs button[aria-selected='true'] {
    color: var(--text);
    border-bottom-color: var(--accent);
    font-weight: 600;
  }
  .tabs button:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: -2px;
  }
  .pane[hidden] {
    display: none;
  }
</style>
