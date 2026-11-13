<script>
  // In-page reminder toasts (lazy chunk, mounted by remind-run.js on the first due reminder).
  // Never takes focus; polite live region; each one goes away after a while or on Dismiss / Watch.
  import { t } from './i18n.svelte.js';
  import { goChannel } from './recent.svelte.js';

  const KEEP = 120 * 1000;
  let list = $state([]);

  export function add(r) {
    if (list.some((x) => x.k === r.k)) return;
    list = [...list, r].slice(-4);
    setTimeout(() => drop(r.k), KEEP);
  }
  const drop = (k) => (list = list.filter((x) => x.k !== k));
  function watch(r) {
    drop(r.k);
    goChannel({ id: r.ch });
  }
</script>

<div class="toasts" role="status" aria-live="polite">
  {#each list as r (r.k)}
    <div class="toast">
      {#if r.logo_id}<img src={`/api/logo/${r.logo_id}`} alt="" />{/if}
      <div class="txt"><b>{r.title || r.name}</b><small>{r.text}</small></div>
      <button class="go" onclick={() => watch(r)}>{t('reminders.watch')}</button>
      <button class="x" onclick={() => drop(r.k)} aria-label={t('reminders.dismiss')} title={t('reminders.dismiss')}>×</button>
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
