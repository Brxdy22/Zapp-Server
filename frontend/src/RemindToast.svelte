<script>
  // In-app reminder banner (lazy chunk, mounted by remind-run.js on the first due reminder): programme title,
  // channel + start, "Switch now" and Dismiss. Web: never takes focus (polite live region), goes after KEEP.
  // TV (AerioTV style): the newest banner takes the D-pad focus on "Switch now" (OK switches: the channel
  // plays full screen), Left / Right / Up / Down move between the banner buttons, Back dismisses; focus goes
  // back where it was. It never steals focus from a text field (keyboard open), and goes after TV_KEEP.
  // Its keys are handled in the capture phase while focus is inside, so a player behind it never seeks/zaps.
  import { onDestroy } from 'svelte';
  import { t } from './i18n.svelte.js';
  import { goChannel } from './recent.svelte.js';
  import { P, play } from './player.svelte.js';
  import { D } from './data.svelte.js';
  import { TV } from './tv.js';
  import { bannerKey } from './bannerkey.js';

  const KEEP = 120 * 1000;
  const TV_KEEP = 60 * 1000;
  let list = $state([]);
  let el = $state();
  let back = null; // TV: where focus was before the banner took it
  const timers = new Map();

  const focusEl = (x) => x && (window.zappTV?.focus || ((y) => y.focus({ preventScroll: true })))(x);
  const isText = (a) => !!a && (a.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName));
  const onNow = (r) => !!P.ch && !P.off && P.ch.id === r.ch;

  export function add(r) {
    if (list.some((x) => x.k === r.k)) return;
    list = [...list, r].slice(-4);
    timers.set(r.k, setTimeout(() => drop(r.k), TV ? TV_KEEP : KEEP));
    if (!TV) return;
    const a = document.activeElement;
    if (isText(a)) return;
    if (!el?.contains(a)) back = a && a !== document.body ? a : null;
    queueMicrotask(() => focusEl(el?.querySelector(`[data-k="${CSS.escape(r.k)}"] button`)));
  }
  function drop(k, restore = true) {
    clearTimeout(timers.get(k));
    timers.delete(k);
    const had = !!el?.contains(document.activeElement);
    list = list.filter((x) => x.k !== k);
    if (!TV || !had) return;
    queueMicrotask(() => {
      const next = el?.querySelector('.toast button');
      if (next) return focusEl(next);
      if (restore && back?.isConnected) focusEl(back);
      back = null;
    });
  }
  function watch(r) {
    drop(r.k, false);
    if (!TV) return goChannel({ id: r.ch });
    // TV: Live with the channel, full screen (a VOD playing stops: one stream at a time)
    back = null;
    const h = `#/live/${r.ch}`;
    if (/^#\/live(\/|$|\?)/.test(location.hash)) location.replace(h);
    else location.hash = h;
    const ch = D.channels.find((c) => c.id === r.ch);
    if (!ch) return;
    if (!onNow(r)) play(ch);
    P.full = true;
  }

  // TV keys while focus is in the banner (window capture: before the players and tvnav's arrows)
  function key(e) {
    if (!TV || !el?.contains(document.activeElement) || e.altKey || e.ctrlKey || e.metaKey) return;
    const btns = [...el.querySelectorAll('button')];
    const act = bannerKey(e.key, btns.indexOf(document.activeElement), btns.length);
    if (!act) return;
    e.preventDefault();
    e.stopImmediatePropagation();
    if (act.go != null) focusEl(btns[act.go]);
    else if (act.ok) document.activeElement.click();
    else if (act.close) drop(document.activeElement.closest('[data-k]')?.dataset.k);
  }
  if (TV) addEventListener('keydown', key, true);
  onDestroy(() => {
    if (TV) removeEventListener('keydown', key, true);
    for (const tm of timers.values()) clearTimeout(tm);
  });
</script>

<div class="toasts" class:tv={TV} bind:this={el} role="status" aria-live="polite" data-nav-trap={TV && list.length ? '' : undefined}>
  {#each list as r (r.k)}
    <div class="toast" data-k={r.k}>
      {#if r.logo_id}<img src={`/api/logo/${r.logo_id}`} alt="" />{/if}
      <div class="txt"><b>{r.title || r.name}</b><small>{onNow(r) ? t('reminders.onNow') : r.text}</small></div>
      {#if !onNow(r)}<button class="go" onclick={() => watch(r)}>{t('reminders.switch')}</button>{/if}
      <button class="x" onclick={() => drop(r.k)} aria-label={t('reminders.dismiss')} title={t('reminders.dismiss')}>{TV ? t('reminders.dismiss') : '×'}</button>
    </div>
  {/each}
</div>

<style>
  .toasts {
    position: fixed;
    top: calc(12px + env(safe-area-inset-top, 0px));
    right: 12px;
    left: 12px;
    z-index: 70;
    display: flex;
    flex-direction: column;
    align-items: flex-end;
    gap: 8px;
    pointer-events: none;
  }
  .toast {
    pointer-events: auto;
    display: flex;
    align-items: center;
    gap: 10px;
    max-width: min(420px, 100%);
    box-sizing: border-box;
    padding: 10px 10px 10px 12px;
    background: var(--surface);
    color: var(--text);
    border: 1px solid var(--border);
    border-left: 4px solid var(--accent);
    border-radius: var(--radius);
    box-shadow: 0 10px 30px rgba(0, 0, 0, 0.35);
    animation: in 0.18s ease-out;
  }
  img {
    width: 36px;
    height: 36px;
    object-fit: contain;
    flex: none;
  }
  .txt {
    display: flex;
    flex-direction: column;
    gap: 2px;
    min-width: 0;
    flex: 1;
  }
  b {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  small {
    color: var(--muted);
    font-size: 0.8rem;
  }
  button {
    font: inherit;
    font-size: 0.85rem;
    cursor: pointer;
    border-radius: 8px;
    flex: none;
  }
  .go {
    background: var(--accent);
    color: var(--on-accent);
    border: 0;
    padding: 6px 12px;
    font-weight: 600;
  }
  .x {
    background: none;
    border: 0;
    color: var(--muted);
    font-size: 1.2rem;
    line-height: 1;
    padding: 4px 6px;
  }
  .x:hover {
    color: var(--text);
  }
  /* TV: bigger, top centre, the focused button lit (D-pad) */
  .tv {
    align-items: center;
    top: calc(24px + env(safe-area-inset-top, 0px));
    z-index: 90;
  }
  .tv .toast {
    max-width: min(640px, 100%);
    padding: 14px 14px 14px 16px;
    gap: 14px;
  }
  .tv b {
    font-size: 1.15rem;
  }
  .tv small {
    font-size: 0.95rem;
  }
  .tv button {
    font-size: 1rem;
    padding: 8px 16px;
    border: 2px solid transparent;
  }
  .tv .x {
    font-size: 1rem;
    border: 2px solid var(--border);
  }
  .tv button:focus {
    outline: none;
    border-color: var(--text);
    box-shadow: 0 0 0 3px var(--accent);
  }
  @keyframes in {
    from {
      opacity: 0;
      transform: translateY(-6px);
    }
  }
  @media (prefers-reduced-motion: reduce) {
    .toast {
      animation: none;
    }
  }
</style>
