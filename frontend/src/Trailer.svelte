<script>
  // Title page trailer layer (0.6-dev82, own lazy chunk, loaded only when a trailer starts). A youtube-nocookie
  // iframe behind the hero shade: the wrapper is inert + aria-hidden + pointer-events none, so clicks, scroll,
  // Tab and the D-pad always reach the page, never the iframe. Starts with sound at the saved level (web
  // zapp.volume, TV 100); the browser refusing sound -> muted + Unmute shown. One big Mute / Unmute button.
  // Out of view (< 30 % of the hero) -> paused, back -> plays. Tab hidden / page hidden -> onend('hidden') and
  // the page removes this component (iframe gone = silence at once, decoder freed). Never writes zapp.volume.
  import { YT, embedUrl, level, parse, cmd, LISTEN, PLAYING, blocked, SOUND_WAIT } from './trailer.js';
  import { t } from './i18n.svelte.js';
  import { TV } from './tv.js';

  // id: YouTube id; sound: start with sound (false = start muted); onstate(playing); onend(reason)
  let { id, sound = true, onstate, onend } = $props();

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
  let box, frame;
  const st = { muted: m0, ours: false, played: false, state: null, ready: false, waited: 0 };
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
      run('playVideo');
    }
  }
  function fallback() {
    muted = true;
    st.muted = true;
    run('mute');
    run('playVideo');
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
        run('playVideo');
        if (!muted) waitT = setTimeout(check, SOUND_WAIT + 50);
      } else if (m.ev === 'state') {
        if (m.v === st.state) return;
        st.state = m.v;
        if (m.v === PLAYING) {
          if (!st.muted) st.played = true;
          st.ours = false;
          if (!on) {
            on = true;
            onstate?.(true);
          }
        } else if (m.v === 0) {
          run('playVideo'); // loop (playlist=id loops too; this covers a missed restart)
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
            st.ours = true;
            run('pauseVideo');
          } else if (st.ours) run('playVideo');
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
<button
  class="trmute"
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

<style>
  .tr {
    position: absolute;
    inset: 0;
    overflow: hidden;
    pointer-events: none;
    container-type: size;
    opacity: 0;
    transition: opacity 0.35s;
  }
  .tr.on {
    opacity: 1;
  }
  iframe {
    position: absolute;
    top: 50%;
    left: 50%;
    width: 100%;
    height: 100%;
    /* cover the hero like the backdrop (object-fit: cover), a little larger: YouTube's corner overlays cropped */
    width: max(100cqw, 177.78cqh);
    height: max(100cqh, 56.25cqw);
    transform: translate(-50%, -50%) scale(1.12);
    border: 0;
    pointer-events: none;
  }
  .trmute {
    position: absolute;
    top: 16px;
    right: 16px;
    z-index: 3;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 8px;
    min-width: 48px;
    height: 48px;
    padding: 0 12px;
    color: var(--text);
    background: color-mix(in srgb, var(--surface) 70%, transparent);
    border: 1px solid var(--border);
    border-radius: 999px;
    font: inherit;
    font-size: 0.95rem;
    font-weight: 600;
    cursor: pointer;
    backdrop-filter: blur(6px);
  }
  .trmute.hot {
    background: var(--accent);
    border-color: transparent;
    color: var(--on-accent);
  }
  .trmute:hover {
    filter: brightness(1.1);
  }
  .trmute svg {
    width: 24px;
    height: 24px;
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
