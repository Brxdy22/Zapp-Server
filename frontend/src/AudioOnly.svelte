<script>
  // dev110 (F2): the audio-only card over a hidden video (live tile / VOD stage). Lazy chunk, mounted only while
  // audio only is on. One 1 s timer while shown (progress), nothing else; no request (logo / poster URL known).
  import { aoProgress } from './audioonly.js';
  import { t } from './i18n.svelte.js';

  // img: picture URL or null; title: text; info(): {sub?, pos?, dur?} (pos / dur same unit) or null, read each
  // second; onclick: tap on the card
  let { img = null, title = '', info = () => null, onclick = null } = $props();
  let frac = $state(null);
  let sub = $state('');
  let bad = $state(false);
  const tick = () => {
    const s = info();
    sub = s?.sub || '';
    frac = s ? aoProgress(s.pos, s.dur) : null;
  };
  $effect(() => {
    tick();
    const iv = setInterval(tick, 1000);
    return () => clearInterval(iv);
  });
</script>

<!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
<div class="ao" role="status" aria-label={t('tools.audioOnly')} onclick={onclick}>
  {#if img && !bad}<img src={img} alt="" decoding="async" onerror={() => (bad = true)} />{:else}<span class="note" aria-hidden="true">♪</span>{/if}
  <b>{title}</b>
  {#if sub}<small>{sub}</small>{/if}
  {#if frac != null}<span class="bar"><i style="width:{(frac * 100).toFixed(1)}%"></i></span>{/if}
  <small class="tag">{t('tools.audioOnly')}</small>
</div>

<style>
  .ao {
    position: absolute;
    inset: 0;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 6px;
    padding: 12px;
    background: #111;
    color: #fff;
    text-align: center;
    overflow: hidden; /* no z-index: the player's own controls (later in the DOM) stay on top */
  }
  img {
    max-width: 40%;
    max-height: 45%;
    object-fit: contain;
  }
  .note {
    font-size: 3rem;
    line-height: 1;
    opacity: 0.6;
  }
  b {
    max-width: 90%;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  small {
    max-width: 90%;
    color: #ccc;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .bar {
    width: min(60%, 320px);
    height: 4px;
    border-radius: 2px;
    background: rgba(255, 255, 255, 0.25);
    overflow: hidden;
  }
  .bar i {
    display: block;
    height: 100%;
    background: var(--accent, #4c8dff);
  }
  .tag {
    opacity: 0.7;
    font-size: 0.75rem;
  }
</style>
