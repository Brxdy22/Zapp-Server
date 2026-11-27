<script>
  // Title page trailer layer (0.6-dev82, own lazy chunk, loaded only when a trailer starts). A youtube-nocookie
  // iframe behind the hero shade: the wrapper is inert + aria-hidden + pointer-events none, so clicks, scroll,
  // Tab and the D-pad always reach the page, never the iframe. Starts with sound at the saved level (web
  // zapp.volume, TV 100); the browser refusing sound -> muted + Unmute shown. One big Mute / Unmute button.
  // Out of view (< 30 % of the hero) -> paused, back -> plays. Tab hidden / page hidden -> onend('hidden') and
  // the page removes this component (iframe gone = silence at once, decoder freed). Never writes zapp.volume.
  // dev87: Pause / Play button (a user pause stays: no resume when back in view). While it plays, the page's
  // details fade after IDLE_MS idle (onhush(true)); listeners on the hero only while playing and not paused.
  // dev94: the frame shows whole (16:9, letterboxed) at the hero top; this component sits in the page's buttons
  // row, Pause / Mute first; the details first fade FIRST_MS after the video really plays.
  import { YT, embedUrl, level, parse, cmd, LISTEN, PLAYING, blocked, SOUND_WAIT, autoResume } from './trailer.js';
  import { idleClock, idleAct, idleTick, hush, IDLE_MS, FIRST_MS } from './trailer.js';
  import { t } from './i18n.svelte.js';
  import { TRK } from './trgate.js';
  import { TV } from './tv.js';
  import { holdAwake } from './tvawake.js';

  // id: YouTube id; sound: start with sound (false = start muted); onstate(playing); onend(reason);
  // onhush(hide): hide the page's details now (idle while playing) or show them again
  let { id, sound = true, onstate, onend, onhush } = $props();

  const readVol = () => {
    try {
      return JSON.parse(localStorage.getItem('zapp.volume') || 'null');
    } catch {
      return null;
    }
  };
  const L = level(TV, TV ? null : readVol());
  // Browser said no sound yet (no tap on this page so far): start muted, Unmute shown at once
  const canSound = () => TV || navigator.userActivation?.hasBeenActive !== false;
  // svelte-ignore state_referenced_locally (props read once: the page remounts this per start)
  const m0 = !sound || L.muted || !canSound();
  let muted = $state(m0);
  // svelte-ignore state_referenced_locally
  const src = embedUrl(id, location.origin, m0);
  let on = $state(false); // playing (iframe faded in)
  let paused = $state(false); // the user paused it
  // dev93: the TV screen stays on while the trailer plays (iframe: no media events reach the page); off on unmount
  $effect(() => {
    holdAwake('trailer', on && !paused);
    return () => holdAwake('trailer', false);
  });
  let box, frame;
  const st = { muted: m0, ours: false, user: false, played: false, state: null, ready: false, waited: 0 };
  let readyAt = 0;

  const post = (m) => frame?.contentWindow?.postMessage(m, YT);
  const run = (f, a) => post(cmd(f, a));

  function soundOn() {
    run('setVolume', [L.vol]);
    run('unMute');
  }
  function toggle() {
    muted = !muted;
    st.muted = muted;
    if (muted) run('mute');
    else {
      st.played = true; // a tap: the browser allows sound now
      soundOn();
      if (!paused) run('playVideo');
    }
  }
  function pauseToggle() {
    paused = !paused;
    st.user = paused;
    st.ours = false;
    run(paused ? 'pauseVideo' : 'playVideo');
  }
  // dev92: Space / k (and the TV remote Play / Pause) pause / play this trailer, not the paused live tile
  $effect(() => {
    TRK.toggle = pauseToggle;
    TRK.paused = () => paused;
    return () => {
      if (TRK.toggle !== pauseToggle) return;
      TRK.toggle = null;
      TRK.paused = () => false;
    };
  });
  function fallback() {
    muted = true;
    st.muted = true;
    run('mute');
    if (!st.user) run('playVideo');
  }

  $effect(() => {
    let listenT = 0;
    let waitT = 0;
    let tries = 0;
    const listen = () => {
      post(LISTEN);
      if (!st.ready && ++tries < 40) listenT = setTimeout(listen, 250);
    };
    const check = () => {
      st.waited = Date.now() - readyAt;
      if (blocked(st)) fallback();
    };
    const msg = (e) => {
      if (e.origin !== YT || !frame || e.source !== frame.contentWindow) return;
      const m = parse(e.data);
      if (!m) return;
      if (m.ev === 'ready') {
        if (st.ready) return;
        st.ready = true;
        readyAt = Date.now();
        if (muted) run('mute');
        else soundOn();
        run(st.user ? 'pauseVideo' : 'playVideo');
        if (!muted) waitT = setTimeout(check, SOUND_WAIT + 50);
      } else if (m.ev === 'state') {
        if (m.v === st.state) return;
        st.state = m.v;
        if (m.v === PLAYING) {
          if (!st.muted) st.played = true;
          st.ours = false;
          if (st.user) run('pauseVideo'); // paused before the player was ready (autoplay=1 started it)
          if (!on) {
            on = true;
            onstate?.(true);
          }
        } else if (m.v === 0) {
          if (!st.user) run('playVideo'); // loop (playlist=id loops too; this covers a missed restart)
        } else if (blocked({ ...st, waited: 0 })) fallback();
      } else if (m.ev === 'error') onend?.('error');
    };
    const vis = () => document.hidden && onend?.('hidden');
    const gone = () => onend?.('hidden');
    addEventListener('message', msg);
    document.addEventListener('visibilitychange', vis);
    addEventListener('pagehide', gone);
    listen(); // until the player answers (the first posts land on about:blank and are dropped)
    // Out of view: pause, back in view: play (one observer on the hero layer)
    let io;
    if (typeof IntersectionObserver === 'function') {
      io = new IntersectionObserver(
        ([e]) => {
          if (!st.ready) return;
          if (e.intersectionRatio < 0.3) {
            if (st.user) return; // already paused by the user: stays theirs
            st.ours = true;
            run('pauseVideo');
          } else if (autoResume(st)) {
            st.ours = false;
            run('playVideo');
          }
        },
        { threshold: [0, 0.3] },
      );
      io.observe(box);
    }
    return () => {
      clearTimeout(listenT);
      clearTimeout(waitT);
      removeEventListener('message', msg);
      document.removeEventListener('visibilitychange', vis);
      removeEventListener('pagehide', gone);
      io?.disconnect();
      if (on) onstate?.(false);
    };
  });

  // Details auto-hide: only while it plays and the user has not paused it (paused / stopped = details shown)
  $effect(() => {
    if (!on || paused || !onhush) return;
    const hero = box?.closest('.hero');
    if (!hero) return;
    const info = hero.querySelector('.info');
    const now = () => performance.now();
    const c = idleClock(now(), FIRST_MS);
    let hover = false;
    let hold = false;
    let cur = false;
    let tm = 0;
    const sync = () => {
      const h = hush({ playing: true, idle: c.idle, hover, hold });
      if (h !== cur) onhush((cur = h));
    };
    const tick = () => {
      const left = idleTick(c, now());
      tm = left ? setTimeout(tick, left) : 0;
      sync();
    };
    const act = () => {
      if (!idleAct(c, now())) return;
      if (!tm) tm = setTimeout(tick, IDLE_MS);
      sync();
    };
    // focus on a detail that would hide (genre / crew link) keeps them shown; the buttons stay visible anyway
    const held = (el) => !!el && hero.contains(el) && !el.closest('.actions, .trctl, .back');
    const fin = (e) => ((hold = held(e.target)), act(), sync());
    const fout = (e) => ((hold = held(e.relatedTarget)), sync());
    const ein = (e) => e.pointerType === 'mouse' && ((hover = true), act(), sync());
    const eout = (e) => e.pointerType === 'mouse' && ((hover = false), act(), sync());
    const o = { passive: true };
    const oc = { passive: true, capture: true };
    hero.addEventListener('pointermove', act, o);
    hero.addEventListener('pointerdown', act, o);
    hero.addEventListener('focusin', fin);
    hero.addEventListener('focusout', fout);
    info?.addEventListener('pointerenter', ein, o);
    info?.addEventListener('pointerleave', eout, o);
    // scroll: capture on the document catches any scroller (the page box on wide screens, the window on phones)
    document.addEventListener('scroll', act, oc);
    document.addEventListener('wheel', act, o);
    document.addEventListener('keydown', act, oc);
    tm = setTimeout(tick, FIRST_MS);
    return () => {
      clearTimeout(tm);
      hero.removeEventListener('pointermove', act, o);
      hero.removeEventListener('pointerdown', act, o);
      hero.removeEventListener('focusin', fin);
      hero.removeEventListener('focusout', fout);
      info?.removeEventListener('pointerenter', ein, o);
      info?.removeEventListener('pointerleave', eout, o);
      document.removeEventListener('scroll', act, oc);
      document.removeEventListener('wheel', act, o);
      document.removeEventListener('keydown', act, oc);
      if (cur) onhush(false);
    };
  });
</script>

<div class="tr" class:on bind:this={box} inert aria-hidden="true">
  <iframe
    bind:this={frame}
    {src}
    title=""
    tabindex="-1"
    allow="autoplay; encrypted-media"
    referrerpolicy="strict-origin-when-cross-origin"
    sandbox="allow-scripts allow-same-origin"
  ></iframe>
</div>
<div class="trctl">
<button
  class="trbtn trpause"
  class:hot={paused}
  onclick={pauseToggle}
  aria-label={t(paused ? 'title.trailerPlayTip' : 'title.trailerPauseTip')}
  title={t(paused ? 'title.trailerPlayTip' : 'title.trailerPauseTip')}
>
  {#if paused}
    <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M8 5l11 7-11 7z" /></svg>
  {:else}
    <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M8 5v14M16 5v14" /></svg>
  {/if}
</button>
<button
  class="trbtn trmute"
  class:hot={muted}
  onclick={toggle}
  aria-pressed={muted}
  aria-label={t('title.trailerMute')}
  title={t(muted ? 'title.trailerUnmute' : 'title.trailerMute')}
>
  {#if muted}
    <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 9h4l5-4v14l-5-4H4zM17 9l5 6M22 9l-5 6" /></svg>
    <span>{t('title.trailerUnmute')}</span>
  {:else}
    <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 9h4l5-4v14l-5-4H4zM16.5 8.5a5 5 0 0 1 0 7M19 6a8.5 8.5 0 0 1 0 12" /></svg>
    <span>{t('title.trailerMuteShort')}</span>
  {/if}
</button>
</div>

<style>
  /* dev94: the whole frame, never cropped: a 16:9 box --trh high (Title.svelte), centred at the hero top
     (containing block: the hero's .inner), under the shade and the details; Pause / Mute join the buttons row */
  .tr {
    position: absolute;
    top: 0;
    left: 50%;
    z-index: -2;
    height: var(--trh, 56.25vw);
    aspect-ratio: 16 / 9;
    max-width: 100%;
    transform: translateX(-50%);
    overflow: hidden;
    pointer-events: none;
    background: #000;
    opacity: 0;
    transition: opacity 0.35s;
  }
  .tr.on {
    opacity: 1;
  }
  iframe {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    border: 0;
    pointer-events: none;
  }
  /* the two buttons are items of the page's buttons row (first: Pause, Mute) */
  .trctl {
    display: contents;
  }
  .trbtn {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 8px;
    box-sizing: border-box;
    min-width: 44px;
    height: 44px;
    padding: 0 14px;
    color: var(--text);
    background: color-mix(in srgb, var(--text) 14%, transparent);
    border: 0;
    border-radius: 999px;
    font: inherit;
    font-weight: 600;
    cursor: pointer;
  }
  .trpause {
    padding: 0;
    width: 44px;
  }
  .trbtn.hot {
    background: var(--accent);
    border-color: transparent;
    color: var(--on-accent);
  }
  .trbtn:hover {
    filter: brightness(1.1);
  }
  .trbtn svg {
    width: 20px;
    height: 20px;
    fill: none;
    stroke: currentColor;
    stroke-width: 2;
    stroke-linecap: round;
    stroke-linejoin: round;
  }
  @media (prefers-reduced-motion: reduce) {
    .tr {
      transition: none;
    }
  }
</style>
