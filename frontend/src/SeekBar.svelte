<script>
  // Live DVR bar for the mini player. Shown on hover / focus / tap of its
  // tile; polls the live window (2 Hz) only while shown.
  // tv: TV control bar row (TvBar.svelte): shown with the bar (on), in flow, track display only (the
  // remote uses the jump / live buttons), jump buttons carry their time.
  import { liveState, seekLive, goLive } from './player.svelte.js';
  import { S, setSetting } from './settings.svelte.js';
  import { t } from './i18n.svelte.js';

  const STEPS = [10, 15, 20, 30];
  const step = $derived(S.skipStep); // Settings tab value, shared with the VOD player
  const nextStep = () => setSetting('skipStep', STEPS[(STEPS.indexOf(step) + 1) % STEPS.length]);

  // lift: Live dock tile, sits above the native <video controls> bar
  let { tv = false, on = false, lift = false } = $props();

  let el;
  let track;
  let shown = $state(false);
  const vis = $derived(tv ? on : shown);
  let st = $state(null); // { start, live, cur, dvr }
  let drag = $state(null); // preview time while dragging

  // Visibility from the parent tile: hover, keyboard focus, touch tap
  $effect(() => {
    if (tv) return;
    const tile = el.parentElement;
    let hideT = 0;
    let hover = false;
    const hideIn = (ms) => {
      clearTimeout(hideT);
      hideT = setTimeout(() => {
        if (!hover && !drag && !tile.contains(document.activeElement)) shown = false;
      }, ms);
    };
    const enter = (e) => {
      if (e.pointerType === 'touch') return;
      hover = true;
      clearTimeout(hideT);
      shown = true;
    };
    const leave = (e) => {
      if (e.pointerType === 'touch') return;
      hover = false;
      hideIn(1200);
    };
    const down = (e) => {
      if (e.pointerType !== 'touch') return;
      shown = true;
      hideIn(3000);
    };
    const fin = () => {
      clearTimeout(hideT);
      shown = true;
    };
    const fout = (e) => {
      if (!tile.contains(e.relatedTarget)) hideIn(1200);
    };
    tile.addEventListener('pointerenter', enter);
    tile.addEventListener('pointerleave', leave);
    tile.addEventListener('pointerdown', down);
    tile.addEventListener('focusin', fin);
    tile.addEventListener('focusout', fout);
    return () => {
      clearTimeout(hideT);
      tile.removeEventListener('pointerenter', enter);
      tile.removeEventListener('pointerleave', leave);
      tile.removeEventListener('pointerdown', down);
      tile.removeEventListener('focusin', fin);
      tile.removeEventListener('focusout', fout);
    };
  });

  // Poll only while shown; assign only on visible change (0.1 s)
  function poll() {
    const s = liveState();
    if (!s) return (st = null);
    const q = (x) => Math.round(x * 10) / 10;
    const n = { start: q(s.start), live: q(s.live), cur: q(s.cur), dvr: s.dvr };
    if (!st || st.start !== n.start || st.live !== n.live || st.cur !== n.cur || st.dvr !== n.dvr) st = n;
  }
  $effect(() => {
    if (!vis) return;
    poll();
    const t = setInterval(() => !document.hidden && poll(), 500);
    return () => clearInterval(t);
  });

  const len = $derived(st ? Math.max(0, st.live - st.start) : 0);
  const pos = $derived(st ? Math.min(st.live, Math.max(st.start, drag ?? st.cur)) : 0);
  const behind = $derived(st ? Math.max(0, st.live - pos) : 0);
  const atLive = $derived(!!st && !st.dvr && drag == null && behind < 3);
  const pct = $derived(len > 0 ? ((pos - st.start) / len) * 100 : 100);

  const fmt = (s) => {
    s = Math.round(s);
    return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
  };

  function skip(d) {
    const s = liveState();
    if (!s) return;
    seekLive(s.cur + d);
    poll();
  }
  function live() {
    goLive();
    poll();
  }

  // Click / drag: preview while moving, one seek on release
  function down(e) {
    if (e.button !== 0 || !st || len <= 0) return;
    e.preventDefault();
    const id = e.pointerId;
    try {
      track.setPointerCapture(id);
    } catch {}
    const r = track.getBoundingClientRect(); // once per drag
    const s0 = st;
    const at = (x) => s0.start + Math.min(1, Math.max(0, (x - r.left) / r.width)) * (s0.live - s0.start);
    let raf = 0;
    let lx = e.clientX;
    drag = at(lx);
    const move = (m) => {
      if (m.pointerId !== id) return;
      lx = m.clientX;
      if (!raf) raf = requestAnimationFrame(() => ((raf = 0), (drag = at(lx))));
    };
    const up = (m) => {
      if (m.pointerId !== id) return;
      track.removeEventListener('pointermove', move);
      track.removeEventListener('pointerup', up);
      track.removeEventListener('pointercancel', up);
      cancelAnimationFrame(raf);
      const t = at(lx);
      drag = null;
      if (m.type === 'pointerup') seekLive(t);
      poll();
    };
    track.addEventListener('pointermove', move);
    track.addEventListener('pointerup', up);
    track.addEventListener('pointercancel', up);
  }

  function key(e) {
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    if (e.key === 'ArrowLeft') skip(-step);
    else if (e.key === 'ArrowRight') skip(step);
    else if (e.key === 'Home' && st) seekLive(st.start);
    else if (e.key === 'End') live();
    else return;
    e.preventDefault();
  }
</script>

<div class="seek" class:vis class:tv class:lift bind:this={el}>
  <button class:jump={tv} onclick={() => skip(-step)} aria-label={t('player.seek.back', { n: step })} title={t('player.seek.backShort', { n: step })}>
    <svg viewBox="0 0 24 24"><path d="M11 7l-5 5 5 5M18 7l-5 5 5 5" /></svg>{#if tv}{step}s{/if}
  </button>
  <div
    class="track"
    bind:this={track}
    onpointerdown={down}
    onkeydown={key}
    role="slider"
    tabindex={tv ? -1 : 0}
    aria-label={t('player.seek.aria')}
    aria-valuemin={0}
    aria-valuemax={Math.round(len)}
    aria-valuenow={Math.round(len - behind)}
    aria-valuetext={atLive ? t('catalog.live') : t('player.seek.behind', { time: fmt(behind) })}
    title={t('player.seek.window', { time: fmt(len), n: step })}
  >
    <div class="rail"><div class="fill" style:transform={`scaleX(${pct / 100})`}></div></div>
    <div class="thumb" style:left={`${pct}%`}></div>
  </div>
  <span class="time">{atLive ? '' : `-${fmt(behind)}`}</span>
  <button class:jump={tv} onclick={() => skip(step)} aria-label={t('player.seek.fwd', { n: step })} title={t('player.seek.fwdShort', { n: step })} disabled={atLive}>
    {#if tv}{step}s{/if}<svg viewBox="0 0 24 24"><path d="M6 7l5 5-5 5M13 7l5 5-5 5" /></svg>
  </button>
  {#if !tv}<button class="step" onclick={nextStep} aria-label={t('player.seek.stepAria', { n: step })} title={t('player.seek.step')}>{step}s</button>{/if}
  <button class="live" class:on={atLive} onclick={live} aria-label={atLive ? t('player.seek.atLive') : t('player.seek.toLive')} title={t('player.seek.toLiveKey')}>
    <i></i>{t('player.seek.live')}
  </button>
</div>

<style>
  .seek {
    position: absolute;
    left: 0;
    right: 0;
    bottom: 0;
    z-index: 4;
    display: flex;
    align-items: center;
    gap: 2px;
    padding: 14px 18px 2px 4px;
    color: #fff;
    background: linear-gradient(transparent, rgba(0, 0, 0, 0.75));
    opacity: 0;
    pointer-events: none;
    transition: opacity 0.15s;
  }
  .seek.vis {
    opacity: 1;
    pointer-events: auto;
  }
  .seek.lift {
    bottom: 44px;
    text-shadow: 0 1px 2px rgb(0 0 0 / 0.8);
  }
  button {
    flex: none;
    display: grid;
    place-items: center;
    width: 26px;
    height: 26px;
    padding: 0;
    color: #fff;
    background: none;
    border: 0;
    border-radius: 6px;
    cursor: pointer;
    font: inherit;
    font-size: 0.7rem;
  }
  button:hover {
    background: rgba(255, 255, 255, 0.15);
  }
  button:disabled {
    opacity: 0.4;
    cursor: default;
  }
  svg {
    width: 16px;
    height: 16px;
    fill: none;
    stroke: currentColor;
    stroke-width: 1.8;
    stroke-linecap: round;
    stroke-linejoin: round;
  }
  .track {
    position: relative;
    flex: 1;
    min-width: 40px;
    height: 20px;
    cursor: pointer;
    touch-action: none;
  }
  .track:focus-visible {
    outline-offset: 0;
  }
  .rail {
    position: absolute;
    left: 0;
    right: 0;
    top: 8px;
    height: 4px;
    border-radius: 2px;
    background: rgba(255, 255, 255, 0.3);
    overflow: hidden;
  }
  .fill {
    height: 100%;
    background: var(--accent);
    transform-origin: left;
  }
  .thumb {
    position: absolute;
    top: 4px;
    width: 12px;
    height: 12px;
    margin-left: -6px;
    border-radius: 50%;
    background: #fff;
    pointer-events: none;
  }
  .time {
    flex: none;
    min-width: 3.2em;
    font-size: 0.7rem;
    text-align: right;
    font-variant-numeric: tabular-nums;
  }
  .step {
    width: auto;
    padding: 0 4px;
  }
  .live {
    width: auto;
    gap: 4px;
    display: flex;
    align-items: center;
    padding: 0 6px;
    font-weight: 600;
  }
  .live i {
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: #888;
  }
  .live.on i {
    background: #e53935;
  }
  /* TV control bar row: in flow, bigger, no hover-only tricks */
  .seek.tv {
    position: static;
    gap: 8px;
    padding: 0;
    background: none;
    transition: none;
  }
  .tv button {
    width: auto;
    height: 40px;
    min-width: 40px;
    border-radius: 20px;
    font-size: 0.85rem;
    background: rgb(255 255 255 / 0.14);
  }
  .tv button.jump {
    width: auto;
    gap: 2px;
    display: flex;
    align-items: center;
    padding: 0 12px;
    font-weight: 600;
    font-variant-numeric: tabular-nums;
  }
  .tv .live {
    padding: 0 14px;
  }
  .tv .time {
    min-width: 3.6em;
    font-size: 0.85rem;
  }
  .tv svg {
    width: 20px;
    height: 20px;
  }
  .tv .track {
    cursor: default;
  }
  @media (max-width: 700px) {
    .step,
    .time {
      display: none;
    }
  }
</style>
