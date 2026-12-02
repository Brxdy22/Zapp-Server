<script>
  // dev114 (F6): online subtitle search dialog of the VOD player (lazy chunk, strings 'osubs'). Opened from the
  // tracks menu "Search online…". One search request on open (server: provider by tmdb / imdb id, else name +
  // year, + season / episode), again only when the language changes. Pick = the server downloads, checks and
  // converts it to WebVTT, caches it and remembers it for this title (this profile); onpick adds it as a track.
  // role=dialog aria-modal: tvnav keeps the D-pad inside on TV; Tab wraps on the web; Esc / TV Back closes.
  // Keys it uses are preventDefault-ed, so the player's own keys (Space, arrows = seek) stay out while it is open.
  import { onMount, tick } from 'svelte';
  import { t, locale } from './i18n.svelte.js';
  import { TV } from './tv.js';
  import { langName, langOptions } from './tracks.js';
  import { firstLang, LKEY } from './osubs.js';
  import { S } from './settings.svelte.js';

  let { base, onpick, onclose } = $props();

  let lang = $state(firstLang(S.subLang, locale(), lsGet()));
  let items = $state(null); // null = loading
  let q = $state(null);
  let err = $state('');
  let busy = $state(''); // ref being downloaded
  let dlg;
  let gen = 0;

  function lsGet() {
    try {
      return localStorage.getItem(LKEY) || '';
    } catch {
      return '';
    }
  }

  async function search() {
    const my = ++gen;
    items = null;
    err = '';
    try {
      const r = await fetch(`${base}/osubs/search?lang=${encodeURIComponent(lang)}`, { cache: 'no-store' });
      const d = await r.json().catch(() => ({}));
      if (my !== gen) return;
      if (!r.ok) throw new Error(d.error || 'down');
      items = d.items || [];
      q = d.q || null;
      if (TV) {
        await tick();
        // TV: from the start spot (Close) or a gone result to the first result; a spot the viewer moved to stays
        const a = document.activeElement;
        if (my === gen && (!dlg?.contains(a) || a?.classList.contains('x') || a === dlg))
          dlg?.querySelector('.res button')?.focus({ preventScroll: true });
      }
    } catch (e) {
      if (my !== gen) return;
      items = [];
      err = ['off', 'key', 'kid', 'down'].includes(e.message) ? e.message : 'down';
    }
  }

  function setLang(v) {
    lang = v;
    try {
      localStorage.setItem(LKEY, v);
    } catch {}
    search();
  }

  async function pick(it) {
    if (busy) return;
    busy = it.ref;
    err = '';
    try {
      const r = await fetch(`${base}/osubs/get`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ref: it.ref }),
      });
      const d = await r.json().catch(() => ({}));
      if (!r.ok || !d.sub) throw new Error(d.error || 'down');
      onpick(d.sub);
    } catch (e) {
      err = ['pack', 'big', 'bad', 'empty', 'key', 'down'].includes(e.message) ? e.message : 'down';
    } finally {
      busy = '';
    }
  }

  const what = () => {
    if (!q) return '';
    const n = q.name || '';
    if (q.kind === 'episode' && q.season != null && q.episode != null)
      return `${n} · S${String(q.season).padStart(2, '0')}E${String(q.episode).padStart(2, '0')}`;
    return q.year ? `${n} (${q.year})` : n;
  };

  const focusable = () => [...(dlg?.querySelectorAll('select, button:not([disabled])') || [])];
  function key(e) {
    const k = e.key;
    if (k === 'Escape' || k === 'GoBack' || k === 'BrowserBack') {
      e.preventDefault();
      e.stopPropagation();
      return onclose();
    }
    const tg = e.target;
    if ((k === 'Enter' || k === ' ') && tg.tagName === 'BUTTON') {
      e.preventDefault();
      return tg.click();
    }
    if (k === 'Tab') {
      const f = focusable();
      const i = f.indexOf(document.activeElement);
      if (e.shiftKey ? i <= 0 : i === f.length - 1) {
        e.preventDefault();
        f[e.shiftKey ? f.length - 1 : 0]?.focus();
      }
      return;
    }
    if (TV || tg.tagName === 'SELECT') return; // TV: tvnav moves (D-pad); a select keeps its own arrows
    if (k === 'ArrowDown' || k === 'ArrowUp') {
      const f = focusable();
      const i = f.indexOf(document.activeElement);
      f[(i + (k === 'ArrowDown' ? 1 : -1) + f.length) % f.length]?.focus();
      e.preventDefault();
    } else if (k === 'ArrowLeft' || k === 'ArrowRight' || k === ' ') e.preventDefault(); // not the player's seek / pause
  }

  onMount(() => {
    // web: the language first (Down goes on to the results); TV: Close until the results land (then the first one)
    dlg?.querySelector(TV ? '.x' : 'select')?.focus({ preventScroll: true });
    search();
  });
</script>

<!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions (Esc closes; backdrop click is a mouse extra) -->
<div class="back osdlg" onclick={(e) => e.target === e.currentTarget && onclose()} onpointerdown={(e) => e.stopPropagation()}>
  <div class="dlg" role="dialog" aria-modal="true" aria-labelledby="os-h" tabindex="-1" bind:this={dlg} onkeydown={key}>
    <div class="head">
      <h2 id="os-h">{t('osubs.title')}</h2>
      <button type="button" class="x" onclick={onclose} aria-label={t('common.close')}>✕</button>
    </div>
    {#if what()}<p class="muted">{what()}</p>{/if}
    <label class="lang">
      <span>{t('osubs.lang')}</span>
      <select value={lang} onchange={(e) => setLang(e.currentTarget.value)}>
        {#if !langOptions(locale()).some((o) => o.code === lang)}<option value={lang}>{langName(lang, locale()) || lang}</option>{/if}
        {#each langOptions(locale()) as o (o.code)}<option value={o.code}>{o.name}</option>{/each}
      </select>
    </label>
    {#if err}<p class="bad" role="alert">{t(`osubs.err.${err}`)}</p>{/if}
    {#if items === null}
      <p class="muted" role="status">{t('osubs.searching')}</p>
    {:else if !items.length && !err}
      <p class="muted" role="status">{t('osubs.none')}</p>
    {:else if items.length}
      <ul class="res" aria-label={t('osubs.results')}>
        {#each items as it (it.ref)}
          <li>
            <button type="button" onclick={() => pick(it)} aria-busy={busy === it.ref} disabled={!!busy && busy !== it.ref}>
              <span class="nm">{it.name}</span>
              <span class="meta">
                {langName(it.lang, locale()) || it.lang || '?'}
                {#if it.hi}<b class="tag" title={t('osubs.hiLong')}>{t('osubs.hi')}</b>{/if}
                {#if it.dl != null}<small>{t('osubs.dl', { n: it.dl })}</small>{/if}
                {#if busy === it.ref}<small>{t('osubs.getting')}</small>{/if}
              </span>
            </button>
          </li>
        {/each}
      </ul>
    {/if}
    <p class="muted small">{t('osubs.note')}</p>
  </div>
</div>

<style>
  .back {
    position: fixed;
    inset: 0;
    z-index: 300;
    display: grid;
    place-items: center;
    padding: 16px;
    background: rgba(0, 0, 0, 0.6);
  }
  :global(html.tv) .back {
    padding: 5vh 5vw; /* TV safe area */
  }
  .dlg {
    width: min(560px, 100%);
    max-height: 100%;
    box-sizing: border-box;
    display: flex;
    flex-direction: column;
    gap: 10px;
    padding: 16px 18px;
    border: 1px solid var(--border, #333);
    border-radius: 12px;
    background: var(--panel, #161616);
    color: var(--text, #fff);
    box-shadow: 0 18px 50px rgba(0, 0, 0, 0.5);
    font-size: 0.95rem;
    text-align: left;
  }
  :global(html.tv) .dlg {
    width: min(760px, 100%);
    font-size: 1.25rem; /* 10-foot */
  }
  .dlg:focus {
    outline: none;
  }
  .head {
    display: flex;
    align-items: center;
    gap: 8px;
  }
  h2 {
    flex: 1;
    margin: 0;
    font-size: 1.15em;
  }
  p {
    margin: 0;
  }
  .muted {
    color: var(--muted, #aaa);
  }
  .small {
    font-size: 0.8em;
  }
  .bad {
    color: #ff8a80;
  }
  .lang {
    display: flex;
    align-items: center;
    gap: 10px;
  }
  select {
    font: inherit;
    padding: 6px 8px;
    color: var(--text, #fff);
    background: var(--bg, #000);
    border: 1px solid var(--border, #333);
    border-radius: 8px;
    max-width: 60%;
  }
  .res {
    list-style: none;
    margin: 0;
    padding: 0;
    overflow-y: auto;
    min-height: 0;
    display: flex;
    flex-direction: column;
    gap: 4px;
  }
  .res button {
    display: flex;
    flex-direction: column;
    gap: 2px;
    width: 100%;
    padding: 8px 10px;
    border: 1px solid transparent;
    border-radius: 8px;
    background: rgba(255, 255, 255, 0.06);
    color: inherit;
    font: inherit;
    text-align: left;
    cursor: pointer;
  }
  .res button:hover {
    background: rgba(255, 255, 255, 0.12);
  }
  .res button:disabled {
    opacity: 0.5;
    cursor: default;
  }
  .nm {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .meta {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px;
    color: var(--muted, #aaa);
    font-size: 0.85em;
  }
  .tag {
    padding: 0 5px;
    border: 1px solid currentColor;
    border-radius: 4px;
    font-size: 0.85em;
  }
  .x {
    padding: 4px 10px;
    border: 1px solid var(--border, #333);
    border-radius: 999px;
    background: none;
    color: inherit;
    font: inherit;
    cursor: pointer;
  }
  button:focus-visible,
  select:focus-visible,
  :global(html.tv) .dlg button:focus,
  :global(html.tv) .dlg select:focus {
    outline: 3px solid var(--accent, #4c8dff);
    outline-offset: 1px;
  }
</style>
