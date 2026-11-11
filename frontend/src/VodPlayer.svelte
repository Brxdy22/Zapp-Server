<script>
  // Movie player (own lazy chunk). Full page, sidebar hidden by App.
  // Modes: direct = <video src> on the byte proxy (Range), remux/transcode =
  // HLS VOD via hls.js. Volume/mute shared with the live player (zapp.volume).
  import { untrack } from 'svelte';
  import { P, save, exit as exitLive } from './player.svelte.js';

  let { id } = $props();

  const STEPS = [10, 15, 20, 30];
  let step = $state(loadStep());
  function loadStep() {
    try {
      const v = +localStorage.getItem('zapp.skipStep');
      return STEPS.includes(v) ? v : 10;
    } catch {
      return 10;
    }
  }

  let video;
  let info = $state(null);
  let mode = $state('auto'); // requested
  let used = $state(''); // mode actually playing
  let status = $state('Probing source…');
  let error = $state('');
  let paused = $state(true);
  let cur = $state(0);
  let dur = $state(0);
  let buffering = $state(false);
  let startMs = $state(0);
  let drag = $state(null);
  let idle = $state(false);
  let hls = null;
  let t0 = 0;
  let token = 0;

  const release = (beacon) => {
    const url = `/api/vod/movies/${id}/release`;
    if (beacon && navigator.sendBeacon?.(url)) return Promise.resolve();
    return fetch(url, { method: 'POST', keepalive: true }).catch(() => {});
  };

  function teardown() {
    token++;
    hls?.destroy();
    hls = null;
    if (video) {
      video.removeAttribute('src');
      video.load();
    }
  }

  async function start(m = mode) {
    teardown();
    const my = token;
    error = '';
    used = '';
    startMs = 0;
    status = info ? 'Starting…' : 'Probing source…';
    t0 = performance.now();
    try {
      if (!info) {
        const r = await fetch(`/api/vod/movies/${id}/info`);
        const d = await r.json();
        if (!r.ok) throw new Error(d.error || `HTTP ${r.status}`);
        if (my !== token) return;
        info = d;
        dur = d.duration || 0;
      }
      const use = m === 'auto' ? info.auto : m;
      used = use;
      status = 'Starting…';
      video.volume = P.volume;
      video.muted = P.muted;
      const src = `/api/vod/movies/${id}/play?mode=${use}`;
      if (use === 'direct') {
        video.src = src;
      } else {
        const Hls = (await import('hls.js/light')).default;
        if (my !== token) return;
        if (Hls.isSupported()) {
          const h = (hls = new Hls({
            maxBufferLength: 60,
            maxMaxBufferLength: 120,
            backBufferLength: 60,
            // a seek far away restarts ffmpeg upstream: slow first segment
            fragLoadPolicy: {
              default: {
                maxTimeToFirstByteMs: 60000,
                maxLoadTimeMs: 90000,
                timeoutRetry: { maxNumRetry: 2, retryDelayMs: 0, maxRetryDelayMs: 0 },
                errorRetry: { maxNumRetry: 4, retryDelayMs: 1000, maxRetryDelayMs: 8000 },
              },
            },
            manifestLoadPolicy: {
              default: {
                maxTimeToFirstByteMs: 90000,
                maxLoadTimeMs: 90000,
                timeoutRetry: { maxNumRetry: 1, retryDelayMs: 0, maxRetryDelayMs: 0 },
                errorRetry: { maxNumRetry: 1, retryDelayMs: 1000, maxRetryDelayMs: 4000 },
              },
            },
          }));
          h.on(Hls.Events.ERROR, (_, d) => {
            console.warn('vod hls', d.type, d.details, d.response?.code ?? '', d.fatal ? 'fatal' : '');
            if (!d.fatal || h !== hls) return;
            if (d.type === Hls.ErrorTypes.MEDIA_ERROR) return h.recoverMediaError();
            error = `${d.type}: ${d.details}${d.response?.code ? ` (HTTP ${d.response.code})` : ''}`;
          });
          h.loadSource(src);
          h.attachMedia(video);
        } else video.src = src; // Safari native HLS
      }
      video.play().catch((e) => {
        if (e?.name === 'NotAllowedError') {
          video.muted = true;
          video.play().catch(() => {});
        }
      });
    } catch (e) {
      if (my === token) error = `Could not start: ${e.message}`;
    }
  }

  function onError() {
    if (!video?.error || !used) return;
    if (used === 'direct')
      error = `Direct play failed (media error ${video.error.code}). Try remux.`;
    else if (!hls) error = `Playback failed (media error ${video.error.code})`;
  }

  // Shared volume memory with the live player
  function onVolume() {
    P.volume = video.volume;
    P.muted = video.muted;
    save('zapp.volume', { volume: video.volume, muted: video.muted });
  }

  const fmt = (s) => {
    s = Math.max(0, Math.floor(s || 0));
    const h = Math.floor(s / 3600);
    const m = Math.floor((s % 3600) / 60);
    const x = String(s % 60).padStart(2, '0');
    return h ? `${h}:${String(m).padStart(2, '0')}:${x}` : `${m}:${x}`;
  };

  const total = () => (isFinite(video?.duration) && video.duration > 0 ? video.duration : dur);
  function seek(t) {
    if (!video) return;
    video.currentTime = Math.max(0, Math.min(total() - 1, t));
  }
  const skip = (s) => seek(video.currentTime + s);
  function nextStep() {
    step = STEPS[(STEPS.indexOf(step) + 1) % STEPS.length];
    save('zapp.skipStep', step);
  }
  const toggle = () => (video.paused ? video.play().catch(() => {}) : video.pause());
  const fullscreen = () =>
    document.fullscreenElement ? document.exitFullscreen?.() : video.parentElement.requestFullscreen?.();

  function leave() {
    teardown();
    release(false);
    if (document.fullscreenElement) document.exitFullscreen?.();
    location.hash = '#/movies';
  }

  async function pickMode(m) {
    mode = m;
    teardown();
    await release(false); // new mode = fresh upstream, old one gone first
    start(m);
  }

  // Seek bar drag
  let track;
  const at = (e) => {
    const r = track.getBoundingClientRect();
    return Math.max(0, Math.min(1, (e.clientX - r.left) / r.width)) * total();
  };
  function down(e) {
    track.setPointerCapture(e.pointerId);
    drag = at(e);
  }
  const move = (e) => drag != null && (drag = at(e));
  function up(e) {
    if (drag == null) return;
    seek(at(e));
    drag = null;
  }

  // Controls hide after 2.5 s without pointer movement while playing
  let idleT = 0;
  function wake() {
    idle = false;
    clearTimeout(idleT);
    idleT = setTimeout(() => (idle = !video?.paused), 2500);
  }

  function key(e) {
    if (e.target.closest?.('input, textarea')) return;
    const k = e.key;
    if (k === ' ' || k === 'k') toggle();
    else if (k === 'ArrowLeft' || k === 'j') skip(-step);
    else if (k === 'ArrowRight' || k === 'l') skip(step);
    else if (k === 'f') fullscreen();
    else if (k === 'm') video.muted = !video.muted;
    else if (k === 'Escape' && !document.fullscreenElement) leave();
    else return;
    e.preventDefault();
    wake();
  }

  $effect(() => {
    untrack(() => {
      if (P.ch) exitLive(); // one stream at a time: live tiles free their slots
      start('auto');
    });
    const vis = () => document.hidden && video && !video.paused && video.pause();
    const hide = () => release(true);
    document.addEventListener('visibilitychange', vis);
    addEventListener('pagehide', hide);
    addEventListener('keydown', key);
    return () => {
      document.removeEventListener('visibilitychange', vis);
      removeEventListener('pagehide', hide);
      removeEventListener('keydown', key);
      clearTimeout(idleT);
      teardown();
      release(false);
    };
  });

  const pct = $derived(dur ? ((drag ?? cur) / dur) * 100 : 0);
  const shortFmt = $derived((info?.format || '').split(',')[0]);
</script>

<div class="vp" class:idle onpointermove={wake} role="presentation">
  <!-- svelte-ignore a11y_media_has_caption -->
  <video
    bind:this={video}
    playsinline
    onclick={toggle}
    ondblclick={fullscreen}
    onplay={() => ((paused = false), wake())}
    onpause={() => ((paused = true), (idle = false))}
    onplaying={() => {
      buffering = false;
      status = '';
      if (!startMs) startMs = Math.round(performance.now() - t0);
    }}
    onwaiting={() => (buffering = true)}
    ontimeupdate={() => (cur = video.currentTime)}
    ondurationchange={() => isFinite(video.duration) && video.duration > 0 && (dur = video.duration)}
    onvolumechange={onVolume}
    onerror={onError}
  ></video>

  {#if status || buffering}
    <div class="center">{status || 'Buffering…'}</div>
  {/if}
  {#if error}
    <div class="err">
      <p>{error}</p>
      <div>
        <button onclick={() => start(mode)}>Retry</button>
        {#each ['remux', 'transcode'] as m}
          {#if m !== used}<button onclick={() => pickMode(m)}>Try {m}</button>{/if}
        {/each}
      </div>
    </div>
  {/if}

  <div class="top">
    <button class="exit" onclick={leave} title="Exit (Esc)">✕ Exit</button>
    <span class="title">{info?.name ?? ''}{info?.year ? ` (${info.year})` : ''}</span>
    <span class="chip" title="Playback debug">
      <select value={mode} onchange={(e) => pickMode(e.currentTarget.value)} aria-label="Mode">
        {#each ['auto', 'direct', 'remux', 'transcode'] as m}<option value={m}>{m}</option>{/each}
      </select>
      {used || '…'} · {shortFmt || info?.ext || '?'} · {info?.video?.codec ?? '?'}{info?.video?.height ? ` ${info.video.height}p` : ''}/{info?.audio?.codec ?? '-'}{info?.audio?.channels ? ` ${info.audio.channels}ch` : ''}
      · start {startMs ? `${(startMs / 1000).toFixed(1)} s` : '…'}{info?.probe_ms ? ` · probe ${(info.probe_ms / 1000).toFixed(1)} s` : ''}
    </span>
  </div>

  <div class="bar">
    <div
      class="track"
      bind:this={track}
      onpointerdown={down}
      onpointermove={move}
      onpointerup={up}
      role="slider"
      tabindex="-1"
      aria-label="Seek"
      aria-valuemin="0"
      aria-valuemax={Math.round(dur)}
      aria-valuenow={Math.round(cur)}
    >
      <div class="fill" style:width={`${pct}%`}></div>
      <div class="knob" style:left={`${pct}%`}></div>
    </div>
    <div class="ctl">
      <button onclick={toggle} aria-label={paused ? 'Play' : 'Pause'}>{paused ? '▶' : '❚❚'}</button>
      <button onclick={() => skip(-step)} title="Back {step} s (←)">⟲ {step}</button>
      <button onclick={() => skip(step)} title="Forward {step} s (→)">{step} ⟳</button>
      <button class="step" onclick={nextStep} title="Skip step">step {step}s</button>
      <span class="time">{fmt(drag ?? cur)} / {fmt(dur)}</span>
      <span class="grow"></span>
      <button onclick={() => (video.muted = !video.muted)} aria-label="Mute">{P.muted || P.volume === 0 ? '🔇' : '🔊'}</button>
      <input
        type="range"
        min="0"
        max="1"
        step="0.02"
        value={P.muted ? 0 : P.volume}
        oninput={(e) => {
          video.volume = +e.currentTarget.value;
          if (video.volume > 0) video.muted = false;
        }}
        aria-label="Volume"
      />
      <button onclick={fullscreen} aria-label="Fullscreen">⛶</button>
    </div>
  </div>
</div>

<style>
  .vp {
    position: relative;
    height: 100%;
    background: #000;
    border-radius: var(--radius);
    overflow: hidden;
    color: #fff;
  }
  .vp.idle {
    cursor: none;
  }
  video {
    width: 100%;
    height: 100%;
    display: block;
    object-fit: contain;
  }
  .center,
  .err {
    position: absolute;
    inset: 0;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    pointer-events: none;
    font-size: 0.95rem;
    text-shadow: 0 1px 3px #000;
  }
  .err {
    background: rgba(0, 0, 0, 0.7);
    pointer-events: auto;
    text-align: center;
    padding: 16px;
  }
  .top,
  .bar {
    position: absolute;
    left: 0;
    right: 0;
    padding: 10px 14px;
    transition: opacity 0.2s;
  }
  .top {
    top: 0;
    display: flex;
    align-items: center;
    gap: 10px;
    flex-wrap: wrap;
    background: linear-gradient(rgba(0, 0, 0, 0.7), transparent);
  }
  .bar {
    bottom: 0;
    background: linear-gradient(transparent, rgba(0, 0, 0, 0.75));
  }
  .idle .top,
  .idle .bar {
    opacity: 0;
  }
  .title {
    font-weight: 600;
  }
  .chip {
    margin-left: auto;
    font-size: 0.72rem;
    background: rgba(0, 0, 0, 0.55);
    border: 1px solid rgba(255, 255, 255, 0.2);
    border-radius: 999px;
    padding: 3px 10px;
    font-family: ui-monospace, monospace;
  }
  .chip select {
    background: transparent;
    color: inherit;
    border: 0;
    font: inherit;
  }
  .chip option {
    color: #000;
  }
  button {
    background: rgba(255, 255, 255, 0.12);
    color: #fff;
    border: 0;
    border-radius: 8px;
    padding: 6px 10px;
    font: inherit;
    font-size: 0.85rem;
    cursor: pointer;
  }
  button:hover {
    background: rgba(255, 255, 255, 0.24);
  }
  .err button {
    margin: 0 4px;
  }
  .track {
    position: relative;
    height: 16px;
    cursor: pointer;
    touch-action: none;
  }
  .track::before,
  .fill {
    content: '';
    position: absolute;
    left: 0;
    top: 6px;
    height: 4px;
    border-radius: 2px;
  }
  .track::before {
    right: 0;
    background: rgba(255, 255, 255, 0.25);
  }
  .fill {
    background: var(--accent);
  }
  .knob {
    position: absolute;
    top: 2px;
    width: 12px;
    height: 12px;
    margin-left: -6px;
    border-radius: 50%;
    background: #fff;
  }
  .ctl {
    display: flex;
    align-items: center;
    gap: 8px;
    margin-top: 4px;
    flex-wrap: wrap;
  }
  .time {
    font-variant-numeric: tabular-nums;
    font-size: 0.85rem;
  }
  .grow {
    flex: 1;
  }
  .step {
    font-size: 0.72rem;
    opacity: 0.8;
  }
  input[type='range'] {
    width: 90px;
  }
</style>
