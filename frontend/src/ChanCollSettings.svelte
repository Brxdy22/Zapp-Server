<script>
  // Settings > Channel collections (lazy chunk, strings 'chancoll'): this profile's named channel groups (Live
  // guide pills / TV group picker). New, rename, move up / down, delete (asks here first), and per collection its
  // channels with Remove. Channels come from the list already loaded (D.channels, guide order): no extra request
  // besides the writes.
  import { t, tp } from './i18n.svelte.js';
  import { D, loadData, collCreate, collRename, collDelete, collOrder, collSet, toggleFav } from './data.svelte.js';
  import { moved } from './chancoll.js';
  import { applyOrder, moveIn, grabKey, FAV } from './chorder.js';
  import { orders, saveOrder, moveOrderKey } from './chorder.svelte.js';
  import CollName from './CollName.svelte';
  import { tick } from 'svelte';

  loadData();
  let dlg = $state.raw(null); // { but, value } of the name dialog
  let open = $state(null); // collection id whose channels show
  let ask = $state(null); // collection id asked "delete?"
  let err = $state('');

  // dev110 (F2): channels in the stored custom order (chorder.js; none stored = guide order as before)
  const keyOf = (c) => 'n:' + c.name.toLowerCase();
  const chansOf = (c) => {
    const s = new Set(c.uuids);
    return applyOrder(D.channels.filter((x) => s.has(x.uuid)), orders()?.[keyOf(c)]);
  };
  const favList = $derived.by(() => {
    const s = new Set(D.favs);
    return applyOrder(D.channels.filter((x) => s.has(x.id)), orders()?.[FAV]);
  });
  let favOpen = $state(false);
  // Reorder: ↑ / ↓ buttons (mouse), or OK on the channel name grabs it, Up / Down move it, OK / Back drops (TV)
  let grab = $state(null); // 'key|uuid' of the grabbed row
  function shift(k, list, uuid, dir) {
    const next = moveIn(orders()?.[k], list.map((x) => x.uuid), uuid, dir);
    if (!next) return;
    saveOrder(k, next);
    focus(grab === `${k}|${uuid}` ? `[data-grab="${k}|${uuid}"]` : `[data-sh="${k}|${uuid}|${dir}"]`, `[data-grab="${k}|${uuid}"]`);
  }
  function grabKeydown(e, k, list, uuid) {
    if (grab !== `${k}|${uuid}`) return;
    const a = grabKey(e.key);
    if (a == null) return;
    e.preventDefault();
    e.stopPropagation();
    if (a === 'drop') grab = null;
    else shift(k, list, uuid, a);
  }
  const fail = (r) => (err = r === 'ok' ? '' : t('chancoll.err.' + (['exists', 'limit', 'name', 'full', 'kid'].includes(r) ? r : 'error')));

  async function save(name) {
    if (dlg.but == null) {
      const r = await collCreate(name);
      if (r.err) return r.err === 'name' ? 'empty' : r.err === 'exists' || r.err === 'limit' ? r.err : 'error';
    } else {
      const was = D.colls.find((x) => x.id === dlg.but);
      const r = await collRename(dlg.but, name);
      if (r !== 'ok') return r === 'exists' ? r : 'error';
      const now = D.colls.find((x) => x.id === dlg.but);
      if (was && now) moveOrderKey(keyOf(was), keyOf(now)); // dev110: the custom order follows the name
    }
    dlg = null;
    return '';
  }
  // aria-disabled at the ends, never disabled: a focused button turning disabled loses focus on TV (dev52)
  async function move(id, dir) {
    const next = moved(D.colls, id, dir);
    if (next === D.colls) return;
    const done = collOrder(next);
    focus(`[data-mv="${id}:${dir}"]`); // the row moved: keep the focus on its button
    fail(await done);
  }
  // a button that leaves the DOM drops focus to <body> (TV: the D-pad is lost): put it on the next sensible one
  let box;
  const focus = (...sels) =>
    tick().then(() => sels.map((q) => box?.querySelector(q)).find(Boolean)?.focus({ preventScroll: true }));
  async function del(id) {
    ask = null;
    const was = D.colls.find((x) => x.id === id);
    const r = await collDelete(id);
    if (r === 'ok' && was) moveOrderKey(keyOf(was), null);
    fail(r);
    focus('.add');
  }
  function askDel(id, on) {
    ask = on ? id : null;
    focus(on ? `[data-yes="${id}"]` : `[data-del="${id}"]`);
  }
  async function drop(c, uuid) {
    fail(await collSet(c.id, uuid, false));
    focus(`[data-chs="${c.id}"] .rm`, `[data-nm="${c.id}"]`);
  }
  const hideImg = (e) => (e.currentTarget.style.visibility = 'hidden');
</script>

{#snippet chRow(k, list, ch, j)}
  {@const id = `${k}|${ch.uuid}`}
  <span class="cn">
    <button
      class="chgrab"
      class:on={grab === id}
      data-grab={id}
      aria-pressed={grab === id}
      title={t('chancoll.grabHint')}
      onclick={() => (grab = grab === id ? null : id)}
      onkeydown={(e) => grabKeydown(e, k, list, ch.uuid)}
      onblur={() => grab === id && setTimeout(() => document.activeElement?.dataset?.grab !== id && grab === id && (grab = null))}
    >
      {#if ch.logo_id}<img src={`/api/logo/${ch.logo_id}`} alt="" loading="lazy" decoding="async" onerror={hideImg} />{/if}
      {#if ch.number != null}<small>{ch.number}</small>{/if}
      {ch.name}
    </button>
  </span>
  <span class="btns">
    <button data-sh={`${id}|-1`} onclick={() => shift(k, list, ch.uuid, -1)} aria-disabled={j === 0} aria-label={t('chancoll.chUp', { name: ch.name })}>↑</button>
    <button data-sh={`${id}|1`} onclick={() => shift(k, list, ch.uuid, 1)} aria-disabled={j === list.length - 1} aria-label={t('chancoll.chDown', { name: ch.name })}>↓</button>
  </span>
{/snippet}

<section aria-labelledby="cc-h" bind:this={box}>
  <h2 id="cc-h">{t('chancoll.title')}</h2>
  <div class="row">
    <small>{t('chancoll.hint')}</small>
    {#if !D.collsOk}
      <small>{t('common.loading')}</small>
    {:else if !D.colls.length}
      <small>{t('chancoll.none')}</small>
    {/if}
    <ul>
      <!-- dev110 (F2): Favourites order (same reorder as a collection; no rename / delete) -->
      <li>
        <div class="hd">
          <button class="nm" data-nm="fav" aria-expanded={favOpen} onclick={() => (favOpen = !favOpen)}>
            <b>{t('chancoll.favs')}</b> <small>{tp('chancoll.count', favList.length)}</small>
          </button>
          {#if orders()?.[FAV]}<span class="btns"><button onclick={() => saveOrder(FAV, [])}>{t('chancoll.orderReset')}</button></span>{/if}
        </div>
        {#if favOpen}
          {#if !favList.length}<small>{t('chancoll.favsEmpty')}</small>{/if}
          <ul class="chs" data-chs="fav">
            {#each favList as ch, j (ch.uuid)}
              <li>
                {@render chRow(FAV, favList, ch, j)}
                <button class="rm" onclick={() => (toggleFav(ch.id), focus('[data-chs="fav"] .rm', '[data-nm="fav"]'))}>{t('chancoll.remove')}</button>
              </li>
            {/each}
          </ul>
        {/if}
      </li>
      {#each D.colls as c, i (c.id)}
        <li>
          <div class="hd">
            <button class="nm" data-nm={c.id} aria-expanded={open === c.id} onclick={() => (open = open === c.id ? null : c.id)}>
              <b>{c.name}</b> <small>{tp('chancoll.count', chansOf(c).length)}</small>
            </button>
            <span class="btns">
              <button data-mv={`${c.id}:-1`} onclick={() => move(c.id, -1)} aria-disabled={i === 0} aria-label={t('chancoll.up', { name: c.name })}>↑</button>
              <button data-mv={`${c.id}:1`} onclick={() => move(c.id, 1)} aria-disabled={i === D.colls.length - 1} aria-label={t('chancoll.down', { name: c.name })}>↓</button>
              {#if orders()?.[keyOf(c)]}<button onclick={() => saveOrder(keyOf(c), [])}>{t('chancoll.orderReset')}</button>{/if}
              <button onclick={() => (dlg = { but: c.id, value: c.name })}>{t('chancoll.renameBtn')}</button>
              {#if ask === c.id}
                <button class="danger" data-yes={c.id} onclick={() => del(c.id)}>{t('chancoll.delYes')}</button>
                <button onclick={() => askDel(c.id, false)}>{t('common.cancel')}</button>
              {:else}
                <button data-del={c.id} onclick={() => askDel(c.id, true)}>{t('chancoll.del')}</button>
              {/if}
            </span>
          </div>
          {#if c.gone}<small>{t('chancoll.gone', { n: c.gone })}</small>{/if}
          {#if open === c.id}
            {@const list = chansOf(c)}
            {#if !list.length}<small>{t('chancoll.empty')}</small>{/if}
            <ul class="chs" data-chs={c.id}>
              {#each list as ch, j (ch.uuid)}
                <li>
                  {@render chRow(keyOf(c), list, ch, j)}
                  <button class="rm" onclick={() => drop(c, ch.uuid)}>{t('chancoll.remove')}</button>
                </li>
              {/each}
            </ul>
          {/if}
        </li>
      {/each}
    </ul>
    <div><button class="add" onclick={() => (dlg = { but: null, value: '' })} disabled={!D.collsOk}>{t('chancoll.newBtn')}</button></div>
    {#if err}<small class="bad" role="alert">{err}</small>{/if}
  </div>
</section>
{#if dlg}<CollName value={dlg.value} but={dlg.but} onsave={save} oncancel={() => (dlg = null)} />{/if}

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
    flex-direction: column;
    gap: 4px;
    padding: 4px 0;
    border-bottom: 1px solid var(--border);
  }
  .hd,
  .chs li {
    display: flex;
    flex-direction: row;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 8px;
  }
  .chs {
    padding-left: 12px;
  }
  .chs li {
    border-bottom: 0;
    flex-wrap: nowrap; /* dev110: name, ↑ ↓, Remove on one line (TV: Left from ↑ reaches the name) */
  }
  .btns {
    display: inline-flex;
    flex-wrap: wrap;
    gap: 6px;
  }
  .nm {
    border: 0;
    background: none;
    padding: 4px 0;
    text-align: left;
    min-width: 0;
  }
  .chgrab {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    min-width: 0;
    max-width: 100%;
    overflow: hidden;
    white-space: nowrap;
    border: 1px solid transparent;
    background: none;
    padding: 2px 6px;
    text-align: left;
  }
  .chgrab.on {
    border-color: var(--accent, #4c8dff);
    background: var(--bg);
  }
  .cn {
    flex: 1;
    display: inline-flex;
    align-items: center;
    gap: 8px;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  img {
    width: 28px;
    height: 20px;
    object-fit: contain;
    flex: none;
  }
  button {
    flex: none;
    width: auto;
    padding: 4px 12px;
    font: inherit;
    color: var(--text);
    background: var(--bg);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    cursor: pointer;
  }
  button:disabled,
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
