<script>
  // Settings > EPG time offset (lazy chunk, dev91 / 1.0 plan S7): minutes per EPG source for a guide whose
  // times are off (wrong time zone in the source). Saved as the shared setting epgOffsets; the server shifts the
  // guide, now/next and reminders once (guide.py), so web and TV see the same times. One GET on open, one PUT
  // per change (debounced). Web only: TVs may not change settings (devices.DENY).
  import { t } from './i18n.svelte.js';
  import { MAX, STEP, clampOff, fmtOff, stepOff, toSetting } from './epgoff.js';

  let list = $state(null); // [{id, name, offset}], null while loading
  let msg = $state('');
  let bad = $state(false);
  let timer = 0;

  async function load() {
    try {
      const r = await fetch('/api/settings/epg-sources');
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      list = (await r.json()).sources || [];
    } catch (e) {
      list = [];
      bad = true;
      msg = t('common.failed', { error: e.message || e });
    }
  }
  load();

  async function save() {
    timer = 0;
    try {
      const r = await fetch('/api/settings', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ epgOffsets: toSetting(list) }),
      });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      bad = false;
      msg = t('epgoff.saved');
    } catch (e) {
      bad = true;
      msg = t('common.failed', { error: e.message || e });
    }
  }

  function set(i, v) {
    const m = clampOff(v);
    if (list[i].offset === m) return;
    list[i].offset = m;
    msg = '';
    clearTimeout(timer);
    timer = setTimeout(save, 400);
  }

  const human = (m) => fmtOff(m, t('epgoff.h'), t('epgoff.min'));
</script>

<section aria-labelledby="epgoff-h">
  <h2 id="epgoff-h">{t('epgoff.title')}</h2>
  <div class="row">
    <small id="epgoff-hint">{t('epgoff.hint', { max: MAX / 60 })}</small>
    {#if list === null}
      <small>{t('common.loading')}</small>
    {:else if !list.length}
      {#if !bad}<small>{t('epgoff.empty')}</small>{/if}
    {:else}
      <ul>
        {#each list as s, i (s.id)}
          <li>
            <label for="epgoff-{s.id}">{s.name}</label>
            <span class="ctl">
              <button class="btn" type="button" disabled={s.offset <= -MAX} onclick={() => set(i, stepOff(s.offset, -1))}
                aria-label={t('epgoff.less', { name: s.name, n: STEP })}>−</button
              >
              <input
                id="epgoff-{s.id}"
                type="number"
                inputmode="numeric"
                min={-MAX}
                max={MAX}
                step="1"
                value={s.offset}
                aria-describedby="epgoff-hint epgoff-v-{s.id}"
                onchange={(e) => {
                  set(i, e.currentTarget.value);
                  e.currentTarget.value = String(list[i].offset);
                }}
              />
              <button class="btn" type="button" disabled={s.offset >= MAX} onclick={() => set(i, stepOff(s.offset, 1))}
                aria-label={t('epgoff.more', { name: s.name, n: STEP })}>+</button
              >
              <span class="v" id="epgoff-v-{s.id}">{s.offset ? human(s.offset) : t('epgoff.none')}</span>
              <button class="btn" type="button" disabled={!s.offset} onclick={() => set(i, 0)}
                aria-label={t('epgoff.resetAria', { name: s.name })}>{t('epgoff.reset')}</button
              >
            </span>
          </li>
        {/each}
      </ul>
    {/if}
    {#if msg}<p class="msg" class:bad role="status">{msg}</p>{/if}
  </div>
</section>

<style>
  /* same look as Settings.svelte / ProviderOrder.svelte (scoped styles) */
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
    flex-direction: column;
    gap: 8px;
    padding: 8px 0 12px;
  }
  small {
    color: var(--muted);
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
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 6px 10px;
    padding: 6px 8px;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: var(--block);
    min-width: 0;
  }
  label {
    font-weight: 600;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    min-width: 0;
    color: var(--text);
  }
  .ctl {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 6px;
  }
  input {
    width: 5.5em;
    background: var(--surface);
    border: 1px solid var(--border);
    color: var(--text);
    font: inherit;
    font-size: 0.85rem;
    font-variant-numeric: tabular-nums;
    padding: 4px 6px;
    border-radius: 8px;
    text-align: right;
  }
  .v {
    min-width: 7.5em;
    color: var(--muted);
    font-size: 0.85rem;
    font-variant-numeric: tabular-nums;
  }
  .btn {
    background: var(--block);
    border: 1px solid var(--border);
    color: var(--text);
    font: inherit;
    font-size: 0.85rem;
    padding: 4px 12px;
    border-radius: 8px;
    cursor: pointer;
  }
  .btn:hover:not(:disabled) {
    background: var(--block-hover);
  }
  .btn:disabled {
    opacity: 0.4;
    cursor: default;
  }
  .btn:focus-visible,
  input:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 1px;
  }
  .msg {
    margin: 0;
    font-size: 0.8rem;
    color: var(--muted);
  }
  .msg.bad {
    color: #ff8a80;
  }
  :global(html.light) .msg.bad {
    color: #bf2727;
  }
</style>
