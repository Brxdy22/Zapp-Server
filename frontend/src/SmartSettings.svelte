<script>
  // dev111 (F3): Settings > Home rows (lazy chunk, strings 'smart'): this profile's saved smart rows (prefs
  // smartRows). Show / hide, rename (SmartName dialog), delete (asks here first), open the grid, reorder like the
  // dev110 channel order: ↑ / ↓ buttons, or OK on the name grabs it, Up / Down move it, OK / Back drops (TV).
  // Every change: P.prefs at once, one PUT in the background. No request to render.
  import { tick } from 'svelte';
  import { t } from './i18n.svelte.js';
  import { rows, renameSmart, deleteSmart, toggleSmart, moveSmart } from './smartrows.svelte.js';
  import { rowHref, MAX } from './smartrows.js';
  import { grabKey } from './chorder.js';
  import SmartName from './SmartName.svelte';

  let dlg = $state.raw(null); // { but, value } of the rename dialog
  let ask = $state(null); // row id asked "delete?"
  let grab = $state(null); // row id grabbed (TV reorder)
  let err = $state('');
  let box;
  const list = $derived(rows());
  // a button that leaves the DOM drops focus to <body> (TV: the D-pad is lost): put it on the next sensible one
  const focus = (...sels) =>
    tick().then(() => sels.map((q) => box?.querySelector(q)).find(Boolean)?.focus({ preventScroll: true }));
  const done = (p) => p.then((ok) => (err = ok ? '' : t('smart.err.error')));

  function shift(id, dir) {
    const i = list.findIndex((r) => r.id === id);
    if (i < 0 || i + dir < 0 || i + dir >= list.length) return;
    done(moveSmart(id, dir));
    focus(grab === id ? `[data-sgrab="${id}"]` : `[data-ssh="${id}|${dir}"]`, `[data-sgrab="${id}"]`);
  }
  function grabKeydown(e, id) {
    if (grab !== id) return;
    const a = grabKey(e.key);
    if (a == null) return;
    e.preventDefault();
    e.stopPropagation();
    if (a === 'drop') grab = null;
    else shift(id, a);
  }
  async function rename(name) {
    const ok = await renameSmart(dlg.but, name);
    if (!ok) return 'error';
    dlg = null;
    return '';
  }
  function del(id) {
    ask = null;
    done(deleteSmart(id));
    focus('[data-sgrab]', '.shint');
  }
  function askDel(id, on) {
    ask = on ? id : null;
    focus(on ? `[data-syes="${id}"]` : `[data-sdel="${id}"]`);
  }
</script>

<section aria-labelledby="sr-h" bind:this={box}>
  <h2 id="sr-h">{t('smart.set.title')}</h2>
  <div class="row">
    <small class="shint" tabindex="-1">{t('smart.set.hint')} {list.length ? t('smart.set.count', { n: list.length, max: MAX }) : ''}</small>
    {#if !list.length}<small>{t('smart.set.none')}</small>{/if}
    <ul>
      {#each list as r, i (r.id)}
        <li class:off={!r.on}>
          <span class="cn">
            <button
              class="sgrab"
              class:on={grab === r.id}
              data-sgrab={r.id}
              aria-pressed={grab === r.id}
              title={t('smart.set.grabHint')}
              onclick={() => (grab = grab === r.id ? null : r.id)}
              onkeydown={(e) => grabKeydown(e, r.id)}
              onblur={() => grab === r.id && setTimeout(() => document.activeElement?.dataset?.sgrab !== r.id && grab === r.id && (grab = null))}
            >
              <b>{r.name}</b> <small>{t(`smart.set.kind.${r.kind}`)}</small>
            </button>
          </span>
          <span class="btns">
            <button data-ssh={`${r.id}|-1`} onclick={() => shift(r.id, -1)} aria-disabled={i === 0} aria-label={t('smart.set.up', { name: r.name })}>↑</button>
            <button data-ssh={`${r.id}|1`} onclick={() => shift(r.id, 1)} aria-disabled={i === list.length - 1} aria-label={t('smart.set.down', { name: r.name })}>↓</button>
            <button role="switch" aria-checked={r.on} data-stog={r.id} onclick={() => done(toggleSmart(r.id))}>{t(r.on ? 'smart.set.show' : 'smart.set.hidden')}</button>
            <a class="btn" href={rowHref(r)}>{t('smart.set.open')}</a>
            <button onclick={() => (dlg = { but: r.id, value: r.name })}>{t('smart.set.rename')}</button>
            {#if ask === r.id}
              <button class="danger" data-syes={r.id} onclick={() => del(r.id)}>{t('smart.set.delYes')}</button>
              <button onclick={() => askDel(r.id, false)}>{t('common.cancel')}</button>
            {:else}
              <button data-sdel={r.id} onclick={() => askDel(r.id, true)}>{t('smart.set.del')}</button>
            {/if}
          </span>
        </li>
      {/each}
    </ul>
    {#if err}<small class="bad" role="alert">{err}</small>{/if}
  </div>
</section>
{#if dlg}<SmartName value={dlg.value} but={dlg.but} onsave={rename} oncancel={() => (dlg = null)} />{/if}

<style>
  section {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    padding: 4px 16px;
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
  ul {
    list-style: none;
    margin: 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    gap: 4px;
  }
  li {
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 8px;
    padding: 4px 0;
    border-bottom: 1px solid var(--border);
  }
  li.off .sgrab {
    opacity: 0.6;
  }
  .cn {
    flex: 1;
    min-width: 0;
    display: inline-flex;
  }
  .sgrab {
    min-width: 0;
    max-width: 100%;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    border: 1px solid transparent;
    background: none;
    padding: 2px 6px;
    text-align: left;
  }
  .sgrab.on {
    border-color: var(--accent, #4c8dff);
    background: var(--bg);
  }
  .btns {
    display: inline-flex;
    flex-wrap: wrap;
    gap: 6px;
  }
  button,
  .btn {
    flex: none;
    width: auto;
    padding: 4px 12px;
    font: inherit;
    color: var(--text);
    background: var(--bg);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    cursor: pointer;
    text-decoration: none;
  }
  .sgrab {
    background: none;
    border-color: transparent;
  }
  .sgrab.on {
    border-color: var(--accent, #4c8dff);
  }
  button[aria-disabled='true'] {
    opacity: 0.45;
    cursor: default;
  }
  .danger {
    color: var(--danger, #e66);
  }
  small {
    color: var(--muted);
  }
  .bad {
    color: var(--danger, #e66);
  }
</style>
