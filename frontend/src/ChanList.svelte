<script>
  // dev109 (F1): TV channel list over the full-screen live video (TV only, own lazy chunk; Player.svelte opens it
  // on OK). The video keeps playing under it. Header = group (Left / Right), list = only the rows on screen
  // (chanlist.js windowRows, VIS rows), playing channel marked, focus a single listbox (aria-activedescendant),
  // Up / Down (key repeat clamps, a single press wraps), PageUp / PageDown / CH+- page, digits jump, OK plays
  // and closes, Back closes (tvnav.js back(): CL hook first), 8 s without a key closes. aria-modal: tvnav.js
  // traps the D-pad, tvnum.js leaves digits to it. Data: D.channels (kid-filtered by the server), the guide's
  // parsed EPG via zap.now (Live page only), no fetch per key.
  import { onMount, untrack } from 'svelte';
  import { D, loadData } from './data.svelte.js';
  import { P, zap } from './player.svelte.js';
  import { shownRecent, goChannel, seenMap } from './recent.svelte.js';
  import { CO, orders } from './chorder.svelte.js';
  import { t as tt } from './i18n.svelte.js';
  import { isColl } from './chancoll.js';
  import { AM, openActs } from './watch.svelte.js';
  import { RP, reportItem } from './reportopen.svelte.js';
  import { SP, spOpen } from './spstate.svelte.js';
  import { liveList } from './sports-core.js';
  import ScoreChip from './ScoreChip.svelte';
  import { CL, VIS, NUM_MS, FAV, REC, groupItems, listCtx, listOf, indexOfCh, startGroup, stepGroup, moveBy, viewTop, windowRows, numIndex, keyAct, progOf, idleTimer } from './chanlist.js';

  let { onclose } = $props();
  let box = $state();
  let lb = $state();

  // dev110: the guide's custom order / Last watched sort (seen times as at open: no reorder while it is up)
  const arr = $derived(CO.sort === 'num' && !orders() ? null : { sort: CO.sort, ord: orders(), colls: D.colls, seen: CO.sort === 'last' ? untrack(seenMap) : null });
  const ctx = $derived(listCtx(D.channels, D.groups, D.favs, D.colls, shownRecent(), arr));
  const items0 = $derived(groupItems(null, D.colls, { all: tt('guide.all'), favs: tt('guide.favs'), recent: tt('recent.title') }, ctx.chips));
  // dev140: "Live now" first (left of All) while a game is on / starting: its channels in Live now order, chips
  const LIVE = 'spl';
  const items = $derived(SP.n > 0 ? [{ id: LIVE, name: tt('guide.liveNow') }, ...items0] : items0);
  const liveChans = (ev, chans) => {
    const by = new Map(chans.map((c) => [c.id, c]));
    return liveList(ev).map((e) => by.get(e.cid)).filter(Boolean);
  };
  // opens on the guide's group when the playing channel is in it, else All
  let group = $state(untrack(() => startGroup(zap.group?.(), items, ctx, P.ch?.id)));
  const list = $derived(group === LIVE ? liveChans(SP.ev, ctx.channels) : listOf(group, ctx));
  $effect(() => {
    if (group === LIVE && !SP.n) untrack(() => setGroup(null)); // games over / 'sp' gone
  });
  const gname = $derived(items.find((x) => x.id === group)?.name ?? '');
  // selection by channel id: survives a list change; not in the list -> the playing channel, else the first
  let sel = $state(P.ch?.id ?? null);
  const fi = $derived.by(() => {
    const i = indexOfCh(list, sel);
    return i >= 0 ? i : list.length ? Math.max(0, indexOfCh(list, P.ch?.id)) : -1;
  });
  let topS = $state(null); // null: centre the selection (open, group change)
  const top = $derived(
    fi < 0 ? 0 : topS == null ? Math.max(0, Math.min(Math.max(0, list.length - VIS), fi - (VIS >> 1))) : viewTop(fi, topS, VIS, list.length),
  );
  const rows = $derived(windowRows(list, top, VIS));
  let now = $state(Date.now());
  let num = $state('');
  let numT = 0;

  const idle = idleTimer(() => close());
  function close() {
    if (CL.close !== close) return;
    CL.open = false;
    CL.close = null;
    idle.stop();
    clearTimeout(numT);
    onclose?.();
  }
  onMount(() => {
    loadData(); // once per page load (Live has it)
    const spOff = spOpen(); // dev140: a sports surface (status '?sp=1', chips)
    CL.open = true;
    CL.close = close;
    idle.poke();
    lb?.focus({ preventScroll: true });
    const tk = setInterval(() => (now = Date.now()), 30000);
    return () => {
      spOff();
      clearInterval(tk);
      if (CL.close === close || away) {
        CL.open = false;
        CL.close = null;
      }
      idle.stop();
      clearTimeout(numT);
    };
  });

  function to(j) {
    if (j < 0 || !list[j]) return;
    topS = top;
    sel = list[j].id;
  }
  function setGroup(g) {
    group = g;
    topS = null;
    sel = P.ch?.id ?? null;
  }
  function tune(c) {
    if (!c) return;
    close();
    if (c.id === P.ch?.id) return;
    // the guide walks the picked group with CH+/- afterwards (Recent is not a guide group)
    if (group !== REC && group !== LIVE && zap.setGroup && group !== zap.group?.()) zap.setGroup(group);
    goChannel(c);
  }
  function digit(d) {
    num = (num + d).slice(-5);
    clearTimeout(numT);
    numT = setTimeout(() => (num = ''), NUM_MS);
    let j = numIndex(list, num);
    if (j < 0 && group != null) {
      const k = numIndex(ctx.channels, num); // not in this group: All
      if (k >= 0) {
        setGroup(null);
        sel = ctx.channels[k].id;
        return;
      }
    }
    if (j >= 0) {
      topS = null;
      sel = list[j].id;
    }
  }
  function key(e) {
    if (e.altKey || e.ctrlKey || e.metaKey) return;
    idle.poke();
    const k = keyAct(e.key, e.repeat);
    if (!k) return; // media keys etc.: the player's
    e.preventDefault();
    e.stopPropagation();
    if (k.a === 'move') {
      if (num) (num = ''), clearTimeout(numT);
      to(moveBy(fi, k.d, list.length, k.wrap));
    } else if (k.a === 'group') setGroup(stepGroup(items, group, k.d));
    else if (k.a === 'num') digit(k.d);
    else if (k.a === 'tune') tune(list[fi]);
    else if (k.a === 'close') close();
  }
  // dev139: hold OK on the list = the row's action menu (Report a problem); a short OK tunes (tvnav.js 'tvok':
  // the listbox is a [data-hold="ok"], so tvnav owns OK and tells a press from a hold). While focus is in that
  // menu or the report picker the list stays up: no idle close, Back goes to them (CL.close off, tvnav.js
  // back() then sends Escape to the focused menu), focus comes back to the list when they close.
  let away = false;
  function okTune() {
    idle.poke();
    tune(list[fi]);
  }
  function hold() {
    const c = list[fi];
    if (!c) return;
    openActs(lb?.querySelector('.row.on') || lb, [reportItem(c, lb)], lb);
  }
  function backIn() {
    if (!away) return;
    away = false;
    CL.close = close;
    idle.poke();
  }
  $effect(() => {
    // menu and picker both gone without giving focus back (pointer outside): the list takes it again
    if (!AM.anchor && !RP.ch) untrack(() => away && queueMicrotask(() => away && !box?.contains(document.activeElement) && lb?.focus({ preventScroll: true })));
  });
  // focus left the overlay (watchdog, pointer): close without stealing it back
  function out(e) {
    const r = e.relatedTarget;
    if (!r || box?.contains(r)) return;
    if (r.closest?.('[role="menu"], .rpk')) {
      away = true;
      idle.stop();
      if (CL.close === close) CL.close = null;
      return;
    }
    close();
  }
  const empty = $derived(
    group === REC ? tt('player.list.recentEmpty') : group === FAV ? tt('guide.empty.favs') : isColl(group) ? tt('guide.empty.coll') : tt('guide.empty.group'),
  );
  const nowOf = (c) => zap.now?.(c.id) ?? null;
</script>

<!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
<div class="cl" role="dialog" aria-modal="true" aria-label={tt('player.list.aria')} bind:this={box} onkeydown={key} onfocusout={out} onfocusin={backIn} tabindex="-1">
  <div class="gh" aria-label={tt('player.list.groupAria', { name: gname, n: list.length })}>
    <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M15 6l-6 6 6 6" /></svg>
    <b>{gname}</b>
    <span class="n">{num || list.length}</span>
    <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 6l6 6-6 6" /></svg>
  </div>
  <div class="lb" role="listbox" tabindex="-1" bind:this={lb} data-hold="ok" ontvok={okTune} ontvhold={hold} aria-label={gname} aria-activedescendant={fi >= 0 ? `cl-${fi}` : undefined}>
    {#if !D.loaded}
      <p class="msg">{D.error || tt('player.list.loading')}</p>
    {:else if !list.length}
      <p class="msg">{empty}</p>
    {:else}
      {#each rows as r (r.c.id)}
        {@const p = nowOf(r.c)}
        {@const f = progOf(p, now)}
        {@const sc = SP.map[r.c.id]}
        <!-- svelte-ignore a11y_click_events_have_key_events -->
        <div
          id={`cl-${r.i}`}
          class="row"
          class:on={r.i === fi}
          class:cur={r.c.id === P.ch?.id}
          role="option"
          tabindex="-1"
          aria-selected={r.i === fi}
          onclick={() => tune(r.c)}
        >
          <span class="num">{r.c.number ?? ''}</span>
          <span class="logo">{#if r.c.logo_id}<img src={`/api/logo/${r.c.logo_id}`} alt="" decoding="async" onerror={(e) => (e.currentTarget.hidden = true)} />{/if}</span>
          <span class="txt">
            <b>{r.c.name}</b>
            {#if sc}<small class="scw"><ScoreChip c={sc} /></small>{:else if p}<small>{p.title}</small>{/if}
            {#if f != null}<i class="pb"><i style={`width:${Math.round(f * 100)}%`}></i></i>{/if}
          </span>
          {#if r.c.id === P.ch?.id}<span class="pl" aria-label={tt('player.list.playing')}></span>{/if}
        </div>
      {/each}
    {/if}
  </div>
</div>

<style>
  /* TV paint rules (tv.css): solid fill only, no filter or soft drop effects, nothing moves (reduced motion by design) */
  .cl {
    position: absolute;
    top: 0;
    bottom: 0;
    left: 0;
    z-index: 7;
    width: min(460px, 42%);
    display: flex;
    flex-direction: column;
    color: #fff;
    background: rgb(0 0 0 / 0.86);
    outline: none;
  }
  .gh {
    display: flex;
    align-items: center;
    gap: 8px;
    height: 64px;
    padding: 0 14px;
    flex: none;
    border-bottom: 1px solid rgb(255 255 255 / 0.18);
    font-size: 1.15rem;
  }
  .gh b {
    flex: 1;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .gh .n {
    color: #bbb;
    font-variant-numeric: tabular-nums;
  }
  .gh svg {
    width: 22px;
    height: 22px;
    flex: none;
    fill: none;
    stroke: currentColor;
    stroke-width: 2;
  }
  .lb {
    flex: 1;
    min-height: 0;
    overflow: hidden;
    outline: none;
    padding: 4px 0;
  }
  .msg {
    margin: 24px 18px;
    color: #ccc;
  }
  .row {
    display: flex;
    align-items: center;
    gap: 10px;
    height: 54px;
    padding: 0 12px 0 10px;
    border-left: 4px solid transparent;
  }
  .row.on {
    background: rgb(255 255 255 / 0.2);
    outline: 2px solid var(--accent);
    outline-offset: -2px;
  }
  .row.cur {
    border-left-color: var(--accent);
  }
  .num {
    width: 3.2em;
    flex: none;
    text-align: right;
    color: #ccc;
    font-variant-numeric: tabular-nums;
  }
  .logo {
    width: 56px;
    height: 34px;
    flex: none;
    display: grid;
    place-items: center;
  }
  .logo img {
    max-width: 100%;
    max-height: 100%;
    object-fit: contain;
  }
  .txt {
    flex: 1;
    min-width: 0;
    display: flex;
    flex-direction: column;
    gap: 2px;
  }
  .txt b,
  .txt small {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .txt small {
    color: #bbb;
    font-size: 0.82rem;
  }
  .pb {
    display: block;
    height: 3px;
    background: rgb(255 255 255 / 0.22);
  }
  .pb i {
    display: block;
    height: 100%;
    background: var(--accent);
  }
  .pl {
    width: 10px;
    height: 10px;
    flex: none;
    border-radius: 50%;
    background: var(--accent);
  }
</style>
