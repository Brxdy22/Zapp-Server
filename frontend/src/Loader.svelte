<script>
  // dev129: start screen of a live tile / VOD stage until the first frame (both engines; native: over the app's
  // picture, the page is transparent there). Black, a small spinner, the logo / poster and the name fade in late
  // (a fast start shows plain black, no flash). CSS only (transform / opacity on the compositor): no timer, no rAF;
  // the parent removes it on the first 'playing', so nothing runs while playing.
  // img: logo / poster URL or null; title: channel / title name; text: status line (VOD: Starting... / Retrying...)
  let { img = null, title = '', text = '' } = $props();
  let bad = $state(false);
</script>

<div class="ld" role="status" aria-label={text || title}>
  {#if img && !bad}<img src={img} alt="" decoding="async" onerror={() => (bad = true)} />{/if}
  <span class="sp" aria-hidden="true"></span>
  {#if title}<b>{title}</b>{/if}
  {#if text}<small>{text}</small>{/if}
</div>

<style>
  .ld {
    position: absolute;
    inset: 0;
    z-index: 1;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 0.9em;
    padding: 0 16px;
    background: #000;
    color: #fff;
    text-align: center;
    pointer-events: none;
    overflow: hidden;
  }
  img,
  b,
  small {
    opacity: 0;
    animation: ldin 0.35s ease-out 0.25s forwards;
  }
  img {
    max-width: min(30%, 240px);
    max-height: 32%;
    object-fit: contain;
  }
  b {
    max-width: 90%;
    font-size: 1.05em;
    font-weight: 600;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  small {
    font-size: 0.8em;
    color: rgba(255, 255, 255, 0.6);
  }
  .sp {
    width: 28px;
    height: 28px;
    flex: none;
    border-radius: 50%;
    border: 3px solid rgba(255, 255, 255, 0.18);
    border-top-color: rgba(255, 255, 255, 0.85);
    animation: ldspin 0.9s linear infinite;
  }
  @keyframes ldin {
    to {
      opacity: 1;
    }
  }
  @keyframes ldspin {
    to {
      transform: rotate(360deg);
    }
  }
  @media (prefers-reduced-motion: reduce) {
    .sp {
      animation-duration: 2.4s;
    }
  }
</style>
