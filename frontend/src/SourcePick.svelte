<script>
  // Source (provider) picker, lazy chunk. Two places:
  //  - title page (page): before Play, for the movie / the episode Play starts; list fetched once the
  //    browser is idle (cached a minute in sources.js, so the player's picker then opens at once);
  //  - player: in the top bar, a second after the player shows (Shift+P opens it).
  // Player: shows only when the title sits at two or more providers. Title page: always once the list is in
  // (one provider = a disabled button with "Only one source", so the picker is never a mystery). Auto = Settings > Providers order, then best;
  // a pick is kept until Auto or a restart (an episode's pick holds for its series).
  // onpick(source) (optional) does the switch itself (the player: stops the old stream first) and throws
  // on failure; without it the pick is POSTed here. Arrows/Home/End move, Enter/Space pick, Esc closes;
  // keys inside the menu never reach the player's shortcuts.
  import { tick } from 'svelte';
  import { t } from './i18n.svelte.js';
  import { cached, peek, pick, nextIndex, uniq, within } from './sources.js';
  import { zoom, unzoom } from './tv.js';

  let { base, acct = null, open = $bindable(false), onpick, page = false } = $props();

  let d = $state.raw(null); // {sources, current, pick}; set from the cache by the effect below
  let busy = $state(false);
  let msg = $state('');
  let menu = $state();
  let btn = $state();
  let msgT = 0;
  $effect(() => () => clearTimeout(msgT));

  let retry = 0;
  async function load(fresh = false) {
    try {
      d = await cached(base, fresh);
    } catch {
      if (!d) d = null;
      // title page: a slow or failed upstream answer gets one more try a few seconds later
      if (page && !d && !retry) retry = setTimeout(() => load(true), 4000);
    }
  }
  $effect(() => () => clearTimeout(retry));
  $effect(() => {
    base;
    d = peek(base);
    const idle = globalThis.requestIdleCallback;
    if (page && idle) {
      const h = idle(() => load(), { timeout: 1500 });
      return () => cancelIdleCallback(h);
    }
    const tm = setTimeout(load, page ? 300 : 1000);
    return () => clearTimeout(tm);
  });

  // one row per account (a provider may list a title twice; duplicate keys would break the menu)
  const srcs = $derived(uniq(d?.sources));
  const n = $derived(srcs.length);
  const many = $derived(n > 1);
  const one = $derived(page && n === 1); // title page, single provider: shown, not pickable
  // first one not failed = what Auto plays
  const autoSrc = $derived(srcs.find((s) => !s.failed) ?? srcs[0] ?? null);
  const cur = $derived(acct ?? d?.current ?? (page ? (d?.pick ?? autoSrc?.account) : null) ?? null);
  const curSrc = $derived(srcs.find((s) => s.account === cur) ?? null);
  const label = $derived(
    curSrc
      ? `${page && many && d?.pick == null ? `${t('providers.auto')} · ` : ''}${curSrc.name}${page ? [curSrc.ext, curSrc.quality].filter(Boolean).map((x) => ` · ${x}`).join('') : ''}`
      : '',
  );

  // items: Auto + each source
  const items = $derived(d ? [{ account: null }, ...srcs] : []);
  const isOn = (s) => (s.account === null ? d?.pick == null : d?.pick === s.account);

  $effect(() => {
    if (!open) return;
    if (!d) load();
    msg = '';
    tick().then(() => {
      const el = menu?.querySelector('[aria-checked="true"]') || menu?.querySelector('[role="menuitemradio"]');
      el?.focus();
    });
  });

  const shut = () => {
    open = false;
    btn?.focus();
  };
  const PICK_MS = 20000; // a pick that never answers: shown as an error, the picker stays usable
  async function choose(s) {
    if (busy) return;
    if (isOn(s)) return shut(); // already the pick: nothing to switch
    busy = true;
    msg = '';
    try {
      if (onpick) {
        shut();
        await within(onpick(s), PICK_MS, t('providers.timeout'));
        d = peek(base) ?? d;
      } else {
        d = await within(pick(base, s.account), PICK_MS, t('providers.timeout'));
        shut();
      }
    } catch (e) {
      shut();
      msg = t('providers.error', { error: e?.message || e });
      clearTimeout(msgT);
      msgT = setTimeout(() => (msg = ''), 6000);
      d = peek(base) ?? d;
      load(true); // the server may have applied it late: show what it holds now
    } finally {
      busy = false;
    }
  }

  function menuKey(e) {
    e.stopPropagation(); // Space/arrows here pick and move, they do not pause or seek the player
    if (e.key === 'Escape' || e.key === 'P') {
      e.preventDefault();
      open = false;
      btn?.focus();
      return;
    }
    const els = [...menu.querySelectorAll('[role="menuitemradio"]')];
    const j = nextIndex(e.key, els.indexOf(document.activeElement), els.length);
    if (j < 0) return;
    e.preventDefault();
    els[j].focus();
  }

  // page mode sits inside an overflow:hidden hero: place the menu with fixed coords so it is never clipped
  let pos = $state('');
  function place() {
    if (!page || !btn) return (pos = '');
    const z = zoom(); // TV scale: style px = screen px / zoom
    const r = unzoom(btn.getBoundingClientRect(), z);
    const vw = innerWidth / z,
      vh = innerHeight / z;
    const w = Math.min(320, vw - 32);
    const left = Math.max(16, Math.min(r.left, vw - w - 16));
    const below = vh - r.bottom - 12;
    pos = below >= 180 || below >= r.top
      ? `left:${left}px;top:${r.bottom + 6}px;max-height:${Math.max(120, below - 6)}px`
      : `left:${left}px;bottom:${vh - r.top + 6}px;max-height:${Math.max(120, r.top - 18)}px`;
  }
  $effect(() => {
    if (!open || !page) return;
    place();
    const close = (e) => {
      if (!menu?.contains(e.target)) open = false; // fixed menu would drift from its button
    };
    addEventListener('scroll', close, true);
    return () => removeEventListener('scroll', close, true);
  });

  function outside(e) {
    if (open && menu && !menu.contains(e.target) && !btn?.contains(e.target)) open = false;
  }
</script>

<svelte:window onpointerdown={outside} onresize={() => open && place()} />

{#if many || one}
  <span class="sp" class:page>
    <button
      bind:this={btn}
      class="b"
      aria-haspopup="menu"
      aria-expanded={open}
      disabled={one}
      title={t(one ? 'providers.onlyOne' : page ? 'providers.pageTitle' : 'providers.buttonTitle')}
      onclick={() => (open = !open)}
      onkeydown={(e) => e.key === ' ' && e.stopPropagation()}
    >
      {t('providers.button')}{label ? `: ${label}` : ''}{#if page && !one}<span class="car" aria-hidden="true">▾</span>{/if}
    </button>
    {#if one}<span class="one">{t('providers.onlyOne')}</span>{/if}
    {#if open}
      <!-- svelte-ignore a11y_interactive_supports_focus -->
      <div class="m" style={pos || null} role="menu" tabindex="-1" aria-label={t('providers.menu')} bind:this={menu} onkeydown={menuKey}>
        {#each items as s (s.account ?? 'auto')}
          <button
            role="menuitemradio"
            aria-checked={isOn(s)}
            class:on={isOn(s)}
            disabled={busy}
            onclick={() => choose(s)}
          >
            <span class="dot" aria-hidden="true">{isOn(s) ? '●' : ''}</span>
            {#if s.account === null}
              <span class="nm">{t('providers.auto')}</span>
              <small>{autoSrc ? t('providers.autoNow', { name: autoSrc.name }) : t('providers.autoHint')}</small>
            {:else}
              <span class="nm">{s.name}</span>
              <small>
                {[s.ext, s.quality, !page && s.account === cur ? t('providers.playing') : '', s.failed ? t('providers.failed') : '']
                  .filter(Boolean)
                  .join(' · ')}
              </small>
            {/if}
          </button>
        {/each}
      </div>
    {/if}
    {#if msg}<span class="msg" role="alert">{msg}</span>{/if}
  </span>
{/if}

<style>
  .sp {
    position: relative;
  }
  button {
    background: rgba(255, 255, 255, 0.12);
    color: #fff;
    border: 0;
    border-radius: 8px;
    padding: 6px 10px;
    font: inherit;
    font-size: 0.85rem;
    cursor: pointer;
  }
  button:hover:not(:disabled) {
    background: rgba(255, 255, 255, 0.24);
  }
  .b {
    max-width: 16em;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .page {
    display: inline-flex;
    flex-wrap: wrap;
    align-items: center;
    margin: 0;
  }
  .page .b {
    max-width: min(22em, calc(100vw - 48px));
    box-sizing: border-box;
    min-height: 44px;
    padding: 10px 18px;
    border-radius: 999px;
    font-size: inherit;
    font-weight: 600;
    color: var(--text);
    background: color-mix(in srgb, var(--text) 14%, transparent);
  }
  .page .b:hover:not(:disabled) {
    background: color-mix(in srgb, var(--text) 22%, transparent);
  }
  .page .b:disabled {
    cursor: default;
    opacity: 0.75;
  }
  .one {
    margin-left: 8px;
    font-size: 0.8rem;
    color: var(--muted, rgba(127, 127, 127, 0.9));
  }
  .page .b:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 2px;
  }
  .car {
    margin-left: 6px;
    opacity: 0.7;
  }
  .m {
    position: absolute;
    top: calc(100% + 6px);
    left: 0;
    z-index: 5;
    min-width: 220px;
    max-width: min(320px, calc(100vw - 32px));
    max-height: 60vh;
    overflow-y: auto;
    display: flex;
    flex-direction: column;
    gap: 2px;
    padding: 6px;
    background: rgba(20, 20, 20, 0.96);
    border: 1px solid rgba(255, 255, 255, 0.18);
    border-radius: 10px;
    box-shadow: 0 8px 24px rgba(0, 0, 0, 0.5);
  }
  .page .msg {
    position: static; /* the hero clips overflow: shown in flow under the button */
    display: block;
    flex-basis: 100%;
    margin-top: 6px;
  }
  .page .m {
    position: fixed;
    top: auto;
    left: auto;
    z-index: 60;
    background: var(--panel, #1b1b1b);
    border-color: var(--border, rgba(127, 127, 127, 0.3));
  }
  .page .m button {
    color: var(--text);
  }
  .page .m button:hover:not(:disabled) {
    background: var(--hover, rgba(127, 127, 127, 0.15));
  }
  .m button {
    display: grid;
    grid-template-columns: 1.1em 1fr;
    align-items: baseline;
    text-align: left;
    background: transparent;
    column-gap: 6px;
  }
  .m button:focus-visible {
    outline: 2px solid var(--accent, #fff);
    outline-offset: -2px;
  }
  .m button.on {
    background: rgba(255, 255, 255, 0.1);
  }
  .page .m button.on {
    background: var(--accent-soft, rgba(127, 127, 127, 0.2));
  }
  .nm {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  small {
    grid-column: 2;
    opacity: 0.65;
    font-size: 0.72rem;
  }
  .dot {
    font-size: 0.6rem;
  }
  .msg {
    position: absolute;
    top: calc(100% + 6px);
    left: 0;
    z-index: 4;
    width: max-content;
    max-width: min(320px, calc(100vw - 32px));
    padding: 6px 10px;
    border-radius: 8px;
    font-size: 0.75rem;
    color: #fff;
    background: rgba(140, 30, 30, 0.95);
  }
</style>
