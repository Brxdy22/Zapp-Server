<script>
  // Settings > Profiles (lazy chunk): add, rename, recolour, delete (not Default; inline confirm, removes that
  // profile's data). Requests only on a user action; the list comes from the boot GET (profiles.svelte.js).
  import { t } from './i18n.svelte.js';
  import { P, initial, reload, switchTo } from './profiles.svelte.js';
  import { tick } from 'svelte';
  import { TV } from './tv.js';

  const COLORS = ['#e50914', '#f5a623', '#2ecc71', '#1abc9c', '#3498db', '#9b59b6', '#e84393', '#7f8c8d'];
  const EMOJI = ['', '😀', '🦊', '🐼', '🐶', '🚀', '⚽', '🎮', '🎬', '🌟'];

  let edit = $state(null); // null | 'new' | profile id
  let name = $state('');
  let color = $state(COLORS[0]);
  let emoji = $state('');
  let del = $state(null); // id waiting for its confirm
  let busy = $state(false);
  let msg = $state('');
  let bad = $state(false);

  // TV: the editor opening takes the D-pad to its name field, closing gives it back to Edit / Add profile
  // (the button the editor replaced is gone); Back (Escape) in the editor cancels
  let sec;
  let was = null;
  $effect(() => {
    if (!TV) return;
    const e = edit;
    const w = was;
    was = e;
    if (e === w) return;
    tick().then(() => {
      const el =
        e != null ? sec?.querySelector('.ed input') : sec?.querySelector(`[data-pid="${w}"]`) || sec?.querySelector('.act.start button');
      if (el) (window.zappTV?.focus || ((x) => x.focus()))(el);
    });
  });
  function edKey(e) {
    if (e.key !== 'Escape' || busy) return;
    e.preventDefault();
    edit = null;
  }

  function open(p) {
    del = null;
    msg = '';
    edit = p ? p.id : 'new';
    name = p ? p.name : '';
    color = p ? p.color : COLORS[P.list.length % COLORS.length];
    emoji = p ? p.emoji || '' : '';
  }

  async function call(url, method, body) {
    busy = true;
    msg = '';
    try {
      const r = await fetch(url, {
        method,
        headers: body ? { 'Content-Type': 'application/json' } : {},
        body: body ? JSON.stringify(body) : undefined,
      });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) {
        bad = true;
        msg = r.status === 409 ? d.error || t('profiles.limit') : d.error || t('common.failedHttp', { status: r.status });
        return null;
      }
      bad = false;
      await reload();
      return d;
    } catch {
      bad = true;
      msg = t('common.unreachable');
      return null;
    } finally {
      busy = false;
    }
  }

  async function save(e) {
    e.preventDefault();
    const n = name.trim();
    if (!n || busy) return;
    const body = { name: n, color, emoji };
    const d = edit === 'new' ? await call('/api/profiles', 'POST', body) : await call(`/api/profiles/${edit}`, 'PUT', body);
    if (d) {
      msg = edit === 'new' ? t('profiles.added', { name: n }) : t('profiles.saved');
      edit = null;
    }
  }

  async function remove(p) {
    const d = await call(`/api/profiles/${p.id}`, 'DELETE');
    del = null;
    if (!d) return;
    if (p.id === P.active) return switchTo(1);
    msg = t('profiles.deleted', { name: p.name });
  }
</script>

{#snippet editor()}
  <form class="ed" onsubmit={save} onkeydown={TV ? edKey : undefined}>
    <input aria-label={t('profiles.name')} placeholder={t('profiles.name')} maxlength="24" bind:value={name} disabled={busy} />
    <div class="sw" role="radiogroup" aria-label={t('profiles.colour')}>
      {#each COLORS as c (c)}
        <button type="button" role="radio" aria-checked={color === c} aria-label={c} class:on={color === c}
          style:background={c} onclick={() => (color = c)}></button>
      {/each}
    </div>
    <div class="em" role="radiogroup" aria-label={t('profiles.emoji')}>
      {#each EMOJI as x (x)}
        <button type="button" role="radio" aria-checked={emoji === x} class:on={emoji === x}
          aria-label={x || t('profiles.noEmoji')} onclick={() => (emoji = x)}>{x || initial({ name })}</button>
      {/each}
    </div>
    <div class="act">
      <button class="btn pri" type="submit" disabled={busy || !name.trim()}>{edit === 'new' ? t('profiles.add') : t('profiles.save')}</button>
      <button class="btn" type="button" disabled={busy} onclick={() => (edit = null)}>{t('common.cancel')}</button>
    </div>
  </form>
{/snippet}

<section id="profiles" bind:this={sec}>
  <h2>{t('profiles.title')}</h2>
  <div class="row col">
    <div class="lbl"><small>{t('profiles.hint')}</small><small>{t('profiles.aerio')}</small></div>
    <ul>
      {#each P.list as p (p.id)}
        <li>
          {#if edit === p.id}
            {@render editor()}
          {:else}
            <span class="av" style:background={p.color}>{p.emoji || initial(p)}</span>
            <div class="pn">
              <b>{p.name}</b>
              <small>
                {#if p.id === 1}{t('profiles.default')}{/if}
                {#if p.id === P.active}{p.id === 1 ? ' · ' : ''}{t('profiles.current')}{/if}
              </small>
            </div>
            {#if del === p.id}
              <div class="act conf">
                <span class="sure">{t('profiles.deleteConfirm', { name: p.name })}</span>
                <button class="btn danger" disabled={busy} onclick={() => remove(p)}>{t('profiles.yesDelete')}</button>
                <button class="btn" disabled={busy} onclick={() => (del = null)}>{t('common.cancel')}</button>
              </div>
            {:else}
              <div class="act">
                <button class="btn" data-pid={p.id} disabled={busy} onclick={() => open(p)}>{t('profiles.edit')}</button>
                {#if p.id !== 1}
                  <button class="btn danger" disabled={busy} onclick={() => ((del = p.id), (edit = null))}>{t('profiles.delete')}</button>
                {/if}
              </div>
            {/if}
          {/if}
        </li>
      {/each}
    </ul>
    {#if edit === 'new'}
      {@render editor()}
    {:else if P.list.length < P.max}
      <div class="act start"><button class="btn" disabled={busy} onclick={() => open(null)}>{t('profiles.addProfile')}</button></div>
    {:else}
      <small>{t('profiles.limit')}</small>
    {/if}
    {#if msg}<p class="msg" class:bad role="status">{msg}</p>{/if}
    {#await import('./KidSettings.svelte') then M}<M.default />{/await}
  </div>
</section>

<style>
  /* same look as Settings.svelte (scoped styles) */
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
    flex-direction: column;
    gap: 8px;
    padding: 8px 0 12px;
  }
  .lbl {
    display: flex;
    flex-direction: column;
    gap: 3px;
  }
  small {
    color: var(--muted);
    font-size: 0.8rem;
  }
  ul {
    list-style: none;
    margin: 0;
    padding: 0;
  }
  li {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px 12px;
    padding: 8px 0;
    border-top: 1px solid var(--divider);
  }
  .av {
    width: 40px;
    height: 40px;
    border-radius: 9px;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    flex: none;
    color: #fff;
    font-weight: 700;
    font-size: 1.2rem;
    text-shadow: 0 1px 2px rgba(0, 0, 0, 0.35);
  }
  .pn {
    display: flex;
    flex-direction: column;
    gap: 2px;
    min-width: 0;
    flex: 1 1 140px;
  }
  .pn b {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .act {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: flex-end;
    gap: 6px 8px;
    max-width: 100%;
  }
  .act.start {
    justify-content: flex-start;
  }
  .conf {
    flex: 1 1 100%;
  }
  .sure {
    font-size: 0.85rem;
  }
  .ed {
    display: flex;
    flex-direction: column;
    gap: 10px;
    flex: 1 1 100%;
    padding: 8px 0;
  }
  input {
    font: inherit;
    font-size: 0.9rem;
    padding: 7px 10px;
    border-radius: 8px;
    border: 1px solid var(--border);
    background: var(--block);
    color: var(--text);
    width: 16em;
    max-width: 100%;
    box-sizing: border-box;
  }
  .sw,
  .em {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
  }
  .sw button {
    width: 28px;
    height: 28px;
    border-radius: 7px;
    border: 2px solid transparent;
    cursor: pointer;
    padding: 0;
  }
  .sw button.on {
    border-color: var(--text);
  }
  .em button {
    width: 34px;
    height: 34px;
    border-radius: 8px;
    border: 1px solid var(--border);
    background: var(--block);
    color: var(--text);
    font-size: 1.1rem;
    cursor: pointer;
    padding: 0;
  }
  .em button.on {
    border-color: var(--accent);
    background: var(--accent-soft);
  }
  .ed .act {
    justify-content: flex-start;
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
  .btn.pri {
    background: var(--accent);
    border-color: var(--accent);
    color: var(--on-accent);
  }
  .btn.danger {
    color: #ff8a80;
  }
  .msg {
    margin: 0;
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
