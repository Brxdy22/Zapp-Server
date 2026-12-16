<script>
  // 1.1-dev6: one TV's app update in Settings > Devices (lazy chunk, loaded only once a row has an update run or
  // history). Steps, a progress bar (determinate only when the TV sends a pct; TV 1.1 sends 0/25/50/75), the
  // result with icon + text (never colour only), the failure reason, the last result with time, Retry.
  // Pure display: no timers here (Devices.svelte polls), the indeterminate bar is a CSS transform animation.
  // 1.1-dev7: Approve step (awaiting-approval: full bar, waits for a person; the Approve button lives in the row)
  // and cancelled runs (neither ok nor failed).
  // 1.1-dev8: steps + bar only while a run is open (tvapp.js active). A finished run (installed / failed / cancelled)
  // is one compact result line with its time: it never looks like an update in progress.
  // 1.1-dev9 ADB helper runs (status.helper): own short steps (Queued, Waiting for TV, Installing, Waiting for
  // check-in, Installed), never "No response" (status.stale is false for them), Fire TV idle hint, Retry asks the
  // helper again (Devices.svelte onretry), no 6 h TV pause hint.
  import { t } from './i18n.svelte.js';
  import { STEPS, HSTEPS, stepOf, barOf, statusKey, histKey, active, isHelper, fireHint } from './tvapp.js';

  let { d, busy = false, onretry, now } = $props();

  const st = $derived(d.status);
  const hr = $derived(isHelper(st));
  const steps = $derived(hr ? HSTEPS : STEPS);
  const sk = $derived(hr ? 'hsteps' : 'steps');
  const cur = $derived(stepOf(st));
  const bar = $derived(barOf(st));
  const run = $derived(active(st) || (d.requested && !st));
  const ok = $derived(st?.state === 'installed');
  const bad = $derived(st?.state === 'failed');
  const line = $derived.by(() => {
    const k = statusKey(d, now);
    return k ? t(k[0], k[1]) : '';
  });
  // history without the run shown above (its own entry is hist[0] once finished)
  const older = $derived((d.hist || []).slice(st && st.finished ? 1 : 0));
  const fmt = (ts) => (ts ? new Date(ts * 1000).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' }) : '');
  const stepLabel = (s, i) =>
    s === 'installed' && (st?.target || d.available)
      ? t('devices.upd.installedV', { v: st?.target || d.available })
      : s === 'downloading' && i === cur && bar.mode === 'det'
        ? t('devices.upd.downloadingPct', { pct: bar.pct })
        : t(`devices.upd.${sk}.${s}`);
</script>

{#if run || st}
  <div class="up" class:ok class:bad class:stale={st?.stale && run && !hr}>
    {#if run}
      <ol class="steps" aria-hidden="true">
        {#each steps as s, i (s)}
          <li class:done={i < cur} class:cur={i === cur}>{stepLabel(s, i)}</li>
        {/each}
      </ol>
      <div class="bar {bar.mode}" role="progressbar" aria-label={t('devices.upd.progress', { name: d.name })}
        aria-valuemin="0" aria-valuemax="100"
        aria-valuenow={bar.mode === 'det' ? bar.pct : undefined} aria-valuetext={line}>
        <span style:transform={bar.mode === 'det' ? `scaleX(${bar.pct / 100})` : undefined}></span>
      </div>
    {/if}
    <p class="line" role="status">
      {#if ok}<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7.5" /></svg>
      {:else if bad}<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18" /></svg>{/if}
      <span>{line}</span>
      {#if st?.finished}<small>· {fmt(st.finished)}</small>{/if}
    </p>
    {#if bad && st.last}<small class="why">{t('devices.upd.failedAt', { step: t(`devices.upd.${sk}.${steps[cur] || steps[0]}`) })}</small>{/if}
    {#if fireHint(d)}<small>{t('devices.upd.h.fire')}</small>{/if}
    {#if bad && d.available}
      <div class="retry">
        <button class="btn" disabled={busy} onclick={onretry}>{t('devices.upd.retry')}</button>
        {#if !hr}<small>{t('devices.upd.retryHint')}</small>{/if}
      </div>
    {/if}
  </div>
{/if}
{#if older.length}
  <details class="hist">
    <summary>{t('devices.upd.histTitle')}: {t(...histKey(older[0]))} · {fmt(older[0].finished)}</summary>
    <ul>
      {#each older as h, i (i)}
        <li class:bad={h.result === 'failed'}>
          <span aria-hidden="true">{h.result === 'installed' ? '✓' : h.result === 'cancelled' ? '–' : '✕'}</span>
          {t(...histKey(h))} · {fmt(h.finished)}
        </li>
      {/each}
    </ul>
  </details>
{/if}

<style>
  .up {
    display: flex;
    flex-direction: column;
    gap: 4px;
    margin-top: 4px;
    max-width: 640px;
  }
  .steps {
    display: flex;
    flex-wrap: wrap;
    gap: 2px 10px;
    margin: 0;
    padding: 0;
    list-style: none;
    font-size: 0.72rem;
    color: var(--muted);
  }
  .steps li {
    position: relative;
    padding-left: 11px;
  }
  .steps li::before {
    content: '';
    position: absolute;
    left: 0;
    top: 0.45em;
    width: 6px;
    height: 6px;
    border-radius: 50%;
    border: 1px solid currentColor;
    box-sizing: border-box;
  }
  .steps li.done::before {
    background: currentColor;
  }
  .steps li.cur {
    color: var(--text);
    font-weight: 600;
  }
  .steps li.cur::before {
    background: var(--accent);
    border-color: var(--accent);
  }
  .bar {
    position: relative;
    height: 6px;
    border-radius: 3px;
    background: var(--block);
    overflow: hidden;
  }
  .bar span {
    position: absolute;
    inset: 0;
    background: var(--accent);
    transform-origin: left center;
    transform: scaleX(0);
    transition: transform 0.4s ease;
  }
  .bar.ind span {
    width: 30%;
    right: auto;
    transform: none;
    animation: slide 1.4s ease-in-out infinite;
  }
  .stale .bar span {
    opacity: 0.4;
  }
  @keyframes slide {
    from {
      transform: translateX(-100%);
    }
    to {
      transform: translateX(340%);
    }
  }
  @media (prefers-reduced-motion: reduce) {
    .bar.ind span {
      animation: none;
      width: 100%;
      opacity: 0.45;
    }
  }
  .line {
    display: flex;
    align-items: center;
    gap: 5px;
    margin: 0;
    font-size: 0.8rem;
    color: var(--muted);
  }
  .ok .line {
    color: #66bb6a;
  }
  .bad .line,
  .why {
    color: #ff8a80;
  }
  .stale .line {
    color: #ffb74d;
  }
  .line svg {
    width: 14px;
    height: 14px;
    flex: none;
    fill: none;
    stroke: currentColor;
    stroke-width: 3;
    stroke-linecap: round;
    stroke-linejoin: round;
  }
  small {
    color: var(--muted);
    font-size: 0.75rem;
  }
  .retry {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 4px 10px;
  }
  .btn {
    background: var(--block);
    border: 1px solid var(--border);
    color: var(--text);
    font: inherit;
    font-size: 0.8rem;
    padding: 4px 12px;
    border-radius: 8px;
    cursor: pointer;
  }
  .btn:disabled {
    opacity: 0.5;
    cursor: default;
  }
  .hist {
    font-size: 0.75rem;
    color: var(--muted);
    margin-top: 2px;
  }
  .hist summary {
    cursor: pointer;
  }
  .hist ul {
    list-style: none;
    margin: 4px 0 0;
    padding: 0 0 0 12px;
  }
  .hist li.bad span {
    color: #ff8a80;
  }
  :global(html.light) .bad .line,
  :global(html.light) .why,
  :global(html.light) .hist li.bad span {
    color: #bf2727;
  }
  :global(html.light) .ok .line {
    color: #2e7d32;
  }
  :global(html.light) .stale .line {
    color: #935400;
  }
</style>
