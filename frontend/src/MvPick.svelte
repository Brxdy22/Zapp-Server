<script>
  // TV multiview pick mode (TV only, own lazy chunk; Guide.svelte shows it while MV.pick is set). The guide
  // picks: OK on a channel stages it (again = unstage), hold OK > Add to multiview too. Play = the staged
  // channels go into free tiles and the full-screen grid opens; Done = they go in, the guide stays; Clear
  // empties the list. Change mode (tile i, from the tile menu): OK = that tile switches, back to the grid.
  // Back: from the grid to the banner (Play), from the banner it cancels.
  // The banner sits between the guide filters and the grid: Up from the grid's top row and Down from the
  // filters land on Play (Cancel in change mode), Down from the banner goes back to the grid (its row kept).
  // 2+ staged: Play is lit and the remote's Play / Pause key plays (mvnav.js pickKey).
  import { onDestroy, onMount } from 'svelte';
  import { P, T, MV, mvHook, zapTile } from './player.svelte.js';
  import { D } from './data.svelte.js';
  import { t as tt } from './i18n.svelte.js';
  import { addMany, cap, count, inMv } from './mvtv.js';
  import { pickKey, pickReady } from './mvnav.js';

  const tile = MV.pick?.tile ?? -1;
  const first = MV.pick?.id;
  let staged = $state(first != null && !inMv(first) ? [first] : []);
  let msg = $state('');
  let msgT = 0;
  let el = $state();
  const byId = (id) => D.channels.find((c) => c.id === id);
  const names = $derived(staged.map((id) => byId(id)?.name ?? '').filter(Boolean).join(', '));
  const room = $derived(cap() - count() - staged.length);
  const ready = $derived(pickReady(tile >= 0, staged.length));

  function say(k) {
    msg = tt(k, { max: cap() });
    clearTimeout(msgT);
    msgT = setTimeout(() => (msg = ''), 3000);
  }

  mvHook.pick = (ch) => {
    if (!ch) return;
    if (tile >= 0) {
      if (T[tile].ch?.id === ch.id) return done(true);
      if (inMv(ch.id)) return say('mv.already');
      mvHook.cur = tile;
      zapTile(tile, ch);
      return done(true);
    }
    if (staged.includes(ch.id)) return (staged = staged.filter((x) => x !== ch.id));
    if (inMv(ch.id)) return say('mv.already');
    if (room <= 0) return say('mv.full');
    staged = [...staged, ch.id];
  };

  // full: open the full-screen grid (Play, change mode); else stay in the guide
  function done(full) {
    const chs = staged.map(byId).filter(Boolean);
    staged = [];
    MV.pick = null;
    if (chs.length) {
      if (P.off || !P.ch) zapTile(P.active, chs.shift()); // nothing playing: the first gets the sound
      addMany(chs);
    }
    if (full && P.ch && !P.off) P.full = true;
  }
  const cancel = () => (tile >= 0 ? ((mvHook.cur = tile), done(true)) : ((staged = []), (MV.pick = null)));

  const focus = (x) => x && (window.zappTV?.focus || ((y) => y.focus({ preventScroll: true })))(x);
  const toBanner = () => (focus(el?.querySelector(tile >= 0 ? 'button' : 'button.go')), true);
  mvHook.up = toBanner; // Guide: Up from the grid's top row

  // Back (tvnav sends Escape to the focused element): grid -> banner, banner -> cancel. Arrows / media keys:
  // pickKey. Runs before tvnav's window listener, which yields to a used key.
  function key(e) {
    if (e.defaultPrevented || !MV.pick) return;
    const a = document.activeElement;
    if (e.key === 'Escape') {
      e.preventDefault();
      if (el?.contains(a) || (tile < 0 && !staged.length)) return cancel();
      return toBanner();
    }
    const where = el?.contains(a) ? 'banner' : a?.closest?.('.guide .filters') ? 'filters' : '';
    const act = pickKey(e.key, { change: tile >= 0, n: staged.length, where });
    if (!act) return;
    e.preventDefault();
    if (act === 'play') done(true);
    else if (act === 'banner') toBanner();
    else focus(document.querySelector('.guide .grid[role="grid"]'));
  }
  onMount(() => {
    addEventListener('keydown', key);
  });
  onDestroy(() => {
    removeEventListener('keydown', key);
    clearTimeout(msgT);
    if (mvHook.pick) mvHook.pick = null;
    if (mvHook.up === toBanner) mvHook.up = null;
  });
</script>

<div class="mvpick" bind:this={el} role="region" aria-label={tt('mv.pickAria')}>
  <div class="txt">
    {#if tile >= 0}
      <b>{tt('mv.change', { n: tile + 1 })}</b>
      <span>{T[tile].ch?.name ?? ''}</span>
    {:else}
      <b>{tt('mv.add')}</b>
      <span class="n">{tt('mv.count', { n: count() + staged.length, max: cap() })}</span>
      {#if ready}<i class="hint">{tt('mv.playHint')}</i>{/if}
      <span>{names || tt('mv.pickHint')}</span>
    {/if}
    {#if msg}<em>{msg}</em>{/if}
  </div>
  {#if tile >= 0}
    <button onclick={cancel}>{tt('common.cancel')}</button>
  {:else}
    <button onclick={() => (staged = [])} disabled={!staged.length}>{tt('mv.clear')}</button>
    <button class="go" class:ready onclick={() => done(true)}>{tt('mv.play')}</button>
    <button onclick={() => done(false)}>{tt('mv.done')}</button>
  {/if}
</div>

<style>
  .mvpick {
    flex: none;
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 8px 12px;
    border-radius: 10px;
    background: var(--panel);
    border: 2px solid var(--accent);
  }
  .txt {
    flex: 1;
    min-width: 0;
    display: flex;
    align-items: baseline;
    gap: 10px;
    white-space: nowrap;
    overflow: hidden;
  }
  .txt span {
    overflow: hidden;
    text-overflow: ellipsis;
    color: var(--muted);
  }
  .txt .n {
    flex: none;
    color: var(--accent);
    font-weight: 700;
  }
  em {
    flex: none;
    font-style: normal;
    color: var(--accent);
  }
  button {
    flex: none;
    padding: 6px 16px;
    font: inherit;
    border: 0;
    border-radius: 999px;
    background: var(--hover);
    color: var(--text);
  }
  button.go.ready {
    background: var(--accent);
    color: var(--on-accent);
    font-weight: 700;
    box-shadow: 0 0 0 3px color-mix(in srgb, var(--accent) 40%, transparent);
  }
  .hint {
    flex: none;
    font-style: normal;
    font-weight: 600;
    color: var(--accent);
  }
  button:disabled {
    opacity: 0.5;
  }
</style>
