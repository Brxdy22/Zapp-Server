<script>
  // dev141 Settings > TV home rows (lazy chunk, strings 'tvrows'): the profile's Android TV launcher rows (pref
  // tvRows, tvrows.py). Live now row on / off, up to 3 channel groups or collections, order. Groups and collections
  // come from the lists already loaded for this profile (D.groups / D.colls: a kid profile sees its allowed groups
  // only), read when the panel opens. Every change saves at once (PUT /api/profiles/prefs).
  import { t, tp } from './i18n.svelte.js';
  import { P as PR } from './profiles.svelte.js';
  import { D, loadData } from './data.svelte.js';
  import { putPref } from './prefput.js';
  import { rowsOf, liveOn, setLive, addRow, removeRow, moveRow, rowName, choices, extras, ROWS_MAX, LIVE } from './tvrows-core.js';
  import { tick } from 'svelte';

  let err = $state(false);
  let box = $state();
  const rows = $derived(rowsOf(PR.prefs?.tvRows));
  const live = $derived(liveOn(rows));
  const opts = $derived(choices(rows, D.groups, D.colls));
  const full = $derived(extras(rows) >= ROWS_MAX);
  const name = (k) => rowName(k, D.groups, D.colls, t('tvrows.live')) ?? (D.loaded ? t('tvrows.gone') : '…');

  async function save(next, focus) {
    if (next === rows) return;
    err = !(await putPref('tvRows', next));
    if (focus) {
      await tick();
      box?.querySelector(focus)?.focus({ preventScroll: true });
    }
  }
  function add(e) {
    const k = e.currentTarget.value;
    e.currentTarget.value = '';
    if (k) save(addRow(rows, k));
  }
</script>

<section aria-labelledby="tvr-h" bind:this={box}>
  <h2 id="tvr-h">{t('tvrows.title')}</h2>
  <details ontoggle={(e) => e.currentTarget.open && loadData()}>
    <summary>
      <b>{t('tvrows.rows')}</b>
      <small>{rows.length ? tp('tvrows.count', rows.length, { n: rows.length }) : t('tvrows.none')}</small>
    </summary>
    <div class="row">
      <small>{t('tvrows.hint')}</small>
      <label class="chk"><input type="checkbox" checked={live} onchange={(e) => save(setLive(rows, e.currentTarget.checked))} />{t('tvrows.liveToggle')}</label>
      {#if rows.length}
        <ol>
          {#each rows as r, i (r.k)}
            <li>
              <span class="nm">{name(r.k)}</span>
              <button data-tvr={`${r.k}|-1`} onclick={() => save(moveRow(rows, r.k, -1), `[data-tvr="${r.k}|-1"]`)} aria-disabled={i === 0} aria-label={t('tvrows.up', { name: name(r.k) })}>↑</button>
              <button data-tvr={`${r.k}|1`} onclick={() => save(moveRow(rows, r.k, 1), `[data-tvr="${r.k}|1"]`)} aria-disabled={i === rows.length - 1} aria-label={t('tvrows.down', { name: name(r.k) })}>↓</button>
              <button onclick={() => save(r.k === LIVE ? setLive(rows, false) : removeRow(rows, r.k), 'select, input')} aria-label={t('tvrows.remove', { name: name(r.k) })}>✕</button>
            </li>
          {/each}
        </ol>
      {/if}
      {#if full}
        <small>{t('tvrows.full', { n: ROWS_MAX })}</small>
      {:else if opts.length}
        <label class="add">
          <span>{t('tvrows.add')}</span>
          <select onchange={add}>
            <option value="">{t('tvrows.pick')}</option>
            {#each opts as o (o.k)}<option value={o.k}>{o.coll ? '≡ ' : ''}{o.name}</option>{/each}
          </select>
        </label>
      {:else if D.loaded}
        <small>{t('tvrows.noGroups')}</small>
      {/if}
      {#if err}<small class="bad" role="alert">{t('tvrows.err')}</small>{/if}
    </div>
  </details>
</section>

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
  summary {
    display: flex;
    align-items: baseline;
    justify-content: space-between;
    gap: 12px;
    padding: 8px 0 12px;
    cursor: pointer;
  }
  .row {
    display: flex;
    flex-direction: column;
    gap: 8px;
    padding: 0 0 12px;
  }
  .chk,
  .add {
    display: flex;
    align-items: center;
    gap: 8px;
    cursor: pointer;
  }
  ol {
    margin: 0;
    padding: 0;
    list-style: none;
    border-top: 1px solid var(--border);
  }
  li {
    display: flex;
    align-items: center;
    gap: 6px;
    padding: 4px 0;
    border-bottom: 1px solid var(--border);
  }
  .nm {
    flex: 1;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  li button {
    min-width: 32px;
    padding: 2px 8px;
  }
  li button[aria-disabled='true'] {
    opacity: 0.4;
  }
  small {
    color: var(--muted);
  }
  .bad {
    color: var(--danger, #e66);
  }
</style>
