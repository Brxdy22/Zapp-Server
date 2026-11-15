<script>
  // Settings: accent colour, install as app, reminders (part of the lazy Settings chunk).
  import { S, setSetting } from './settings.svelte.js';
  import { t, tp } from './i18n.svelte.js';
  import { ACCENTS, SWATCH } from './c3-core.js';
  import { PWA } from './c3.svelte.js';
  import { RM, removeReminder } from './reminders.svelte.js';
  import { time } from './time.js';
  import { TV } from './tv.js';

  // Accent: radio group, arrow keys move + pick (roving tabindex)
  // TV: Up/Down leave the row (D-pad nav), only Left/Right move + pick
  function accentKey(e) {
    const d = (TV ? { ArrowRight: 1, ArrowLeft: -1 } : { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 })[e.key];
    if (!d) return;
    e.preventDefault();
    const i = (ACCENTS.indexOf(S.accent) + d + ACCENTS.length) % ACCENTS.length;
    setSetting('accent', ACCENTS[i]);
    e.currentTarget.querySelectorAll('button')[i]?.focus();
  }
  const aName = (a) => t(`accent.${a || 'default'}`);

  // Install
  const ios = /iPad|iPhone|iPod/.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
  async function install() {
    const p = PWA.prompt;
    if (!p) return;
    PWA.prompt = null; // one use only
    try {
      await p.prompt();
      const c = await p.userChoice;
      if (c?.outcome === 'accepted') PWA.installed = true;
    } catch {}
  }

  // Notifications permission
  const hasN = typeof Notification !== 'undefined';
  let perm = $state(hasN ? Notification.permission : 'none');
  async function ask() {
    try {
      perm = await Notification.requestPermission();
    } catch {}
  }
  const day = new Intl.DateTimeFormat([], { weekday: 'short' });
  const when = (s) => `${new Date(s).toDateString() === new Date().toDateString() ? '' : day.format(s) + ' '}${time(s)}`;
</script>

<section>
  <h2>{t('accent.title')}</h2>
  <div class="row">
    <div class="lbl"><b>{t('accent.title')}</b><small>{t('accent.hint')}</small></div>
    <!-- svelte-ignore a11y_interactive_supports_focus -->
    <div class="sw" role="radiogroup" aria-label={t('accent.title')} onkeydown={accentKey}>
      {#each ACCENTS as a (a)}
        <button
          role="radio"
          aria-checked={S.accent === a}
          aria-label={aName(a)}
          title={aName(a)}
          tabindex={S.accent === a ? 0 : -1}
          class:on={S.accent === a}
          style="--c:{SWATCH[a]}"
          onclick={() => setSetting('accent', a)}
        ></button>
      {/each}
    </div>
  </div>
</section>

<section>
  <h2>{t('pwa.title')}</h2>
  <div class="row">
    <div class="lbl">
      <b>{t('pwa.install')}</b>
      <small
        >{PWA.installed
          ? t('pwa.installed')
          : PWA.prompt
            ? t('pwa.installHint')
            : ios
              ? t('pwa.iosHint')
              : t('pwa.unavailable')}</small
      >
    </div>
    {#if PWA.prompt && !PWA.installed}<button class="btn" onclick={install}>{t('pwa.install')}</button>{/if}
  </div>
</section>

<section>
  <h2>{t('reminders.title')}</h2>
  <div class="row">
    <div class="lbl">
      <b>{t('reminders.perm')}</b>
      <small
        >{perm === 'granted'
          ? t('reminders.permOn')
          : perm === 'denied'
            ? t('reminders.permOff')
            : perm === 'none'
              ? t('reminders.permNone')
              : t('reminders.hint')}</small
      >
    </div>
    {#if perm === 'default'}<button class="btn" onclick={ask}>{t('reminders.permAsk')}</button>{/if}
  </div>
  <div class="row col">
    <div class="lbl">
      <b>{RM.list.length ? tp('reminders.count', RM.list.length) : t('reminders.title')}</b>
      {#if !RM.list.length}<small>{t('reminders.none')}</small>{/if}
    </div>
    {#if RM.list.length}
      <ul>
        {#each RM.list as r (r.k)}
          <li>
            <span class="when">{when(r.s)}</span>
            <span class="what"><b>{r.title}</b><small>{r.name}</small></span>
            <button class="btn" onclick={() => removeReminder(r.k)} aria-label={`${t('reminders.remove')}: ${r.title}`}
              >{t('reminders.remove')}</button
            >
          </li>
        {/each}
      </ul>
    {/if}
  </div>
</section>

<style>
  section {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    padding: 4px 16px;
    margin-bottom: 18px;
  }
  h2 {
    margin: 12px 0 4px;
    font-size: 0.8rem;
    letter-spacing: 0.06em;
    text-transform: uppercase;
    color: var(--muted);
  }
  .row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 8px 16px;
    padding: 12px 0;
    border-top: 1px solid var(--divider);
  }
  h2 + .row {
    border-top: 0;
  }
  .row.col {
    align-items: stretch;
    flex-direction: column;
  }
  .lbl {
    display: flex;
    flex-direction: column;
    gap: 3px;
    min-width: 0;
    flex: 1 1 260px;
  }
  .row.col .lbl {
    flex: none;
  }
  small {
    color: var(--muted);
    font-size: 0.8rem;
  }
  .sw {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
  }
  .sw button {
    width: 28px;
    height: 28px;
    border-radius: 50%;
    border: 2px solid var(--border);
    background: var(--c);
    padding: 0;
    cursor: pointer;
    box-shadow: inset 0 0 0 2px var(--surface);
  }
  .sw button.on {
    border-color: var(--text);
  }
  .sw button:focus-visible {
    outline: 2px solid var(--text);
    outline-offset: 2px;
  }
  .btn {
    background: var(--block);
    border: 1px solid var(--border);
    color: var(--text);
    font: inherit;
    font-size: 0.85rem;
    padding: 6px 14px;
    border-radius: 8px;
    cursor: pointer;
  }
  .btn:hover {
    background: var(--block-hover);
  }
  ul {
    list-style: none;
    margin: 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    gap: 6px;
  }
  li {
    display: flex;
    align-items: center;
    gap: 12px;
  }
  .when {
    flex: none;
    min-width: 5.5em;
    font-variant-numeric: tabular-nums;
    color: var(--muted);
    font-size: 0.85rem;
  }
  .what {
    display: flex;
    flex-direction: column;
    min-width: 0;
    flex: 1;
  }
  .what b,
  .what small {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
</style>
