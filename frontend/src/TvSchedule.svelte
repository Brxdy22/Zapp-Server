<script>
  // Settings > TVs and updates > App updates: scheduled TV update (1.1-dev11; part of the lazy TvAppSettings chunk).
  // Setting tvAppSchedule {mode, time (server local time), days (weekly, 0 = Mon), via, approve}; the server runs it
  // (tvsched.py). Save = one PUT /api/settings + one GET /api/tvapp (next run); Run now = POST /api/tvapp/schedule/run.
  // Nothing polls. Sends 'zapp:tvsched' (status line) and, after Run now, 'zapp:tvapp' (the TVs pane reloads once).
  import { t, locale } from './i18n.svelte.js';
  import { MODES, VIAS, DAYS, formOf, schedCheck, flipDay, fmtWall, dayName, untilKey, lastRunKeys } from './tvs.js';

  let { data, reload } = $props(); // data: GET /api/tvapp ({schedule, next_run, last_run}); reload() -> fresh GET
  let f = $state(formOf(null)); // filled from data by the effect below
  let errs = $state({});
  let busy = $state('');
  let msg = $state('');
  let bad = $state(false);
  let timeEl = $state(null);
  let daysEl = $state(null);
  let lastSchedule; // the server copy f was last filled from
  $effect(() => {
    if (data?.schedule !== lastSchedule) {
      lastSchedule = data?.schedule;
      f = formOf(data?.schedule); // fresh server copy (after save / reload)
    }
  });

  const nowS = () => Date.now() / 1000;
  const nextLine = $derived(data?.next_run ? fmtWall(data.next_run, locale()) : '');
  const until = $derived(data?.next_run ? untilKey(data.next_run.ts, nowS()) : null);
  const last = $derived(lastRunKeys(data?.last_run));
  const when = (s) => (s ? new Date(s * 1000).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' }) : '');
  const sent = (j) => window.dispatchEvent(new CustomEvent('zapp:tvsched', { detail: { next_run: j?.next_run ?? null } }));

  async function save(e) {
    e.preventDefault();
    if (busy) return;
    const c = schedCheck(f);
    errs = c.ok ? {} : c.errs;
    msg = '';
    if (!c.ok) return (errs.time ? timeEl : daysEl?.querySelector('input'))?.focus();
    busy = 'save';
    try {
      const r = await fetch('/api/settings', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ tvAppSchedule: c.body }) });
      if (!r.ok) throw new Error(r.status === 403 ? t('tvapp.errAdmin') : r.status === 400 ? t('tvapp.sched.errBad') : `HTTP ${r.status}`);
      const j = await reload();
      sent(j);
      bad = false;
      msg = t('tvapp.sched.saved');
    } catch (err) {
      bad = true;
      msg = t('common.failed', { error: err.message || err });
    }
    busy = '';
  }

  async function runNow() {
    if (busy) return;
    busy = 'run';
    msg = '';
    try {
      const r = await fetch('/api/tvapp/schedule/run', { method: 'POST' });
      const j = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(r.status === 403 ? t('tvapp.errAdmin') : j.error || `HTTP ${r.status}`);
      await reload();
      bad = false;
      msg = j.result?.requested ? t('tvapp.sched.ranN', { n: j.result.requested }) : t('tvapp.sched.ran0');
      if (j.result?.requested) window.dispatchEvent(new Event('zapp:tvapp')); // the TVs pane shows the new runs
    } catch (err) {
      bad = true;
      msg = t('common.failed', { error: err.message || err });
    }
    busy = '';
  }
</script>

<div class="row col">
  <b id="tvsched-h">{t('tvapp.sched.title')}</b>
  <small>{t('tvapp.sched.hint')}</small>
  <form onsubmit={save} novalidate aria-labelledby="tvsched-h">
    <div class="line">
      <label class="fld"><span>{t('tvapp.sched.mode')}</span>
        <select bind:value={f.mode}>
          {#each MODES as m (m)}<option value={m}>{t(`tvapp.sched.modes.${m}`)}</option>{/each}
        </select></label>
      {#if f.mode !== 'off'}
        <label class="fld"><span>{t('tvapp.sched.time')}</span>
          <input bind:this={timeEl} type="time" required bind:value={f.time} aria-invalid={!!errs.time}
            aria-describedby={errs.time ? 'tvsched-time-err' : 'tvsched-tz'} oninput={() => (errs.time = undefined)} /></label>
        <label class="fld"><span>{t('tvapp.sched.via')}</span>
          <select bind:value={f.via} aria-describedby="tvsched-via-hint">
            {#each VIAS as v (v)}<option value={v}>{t(`tvapp.sched.vias.${v}`)}</option>{/each}
          </select></label>
      {/if}
    </div>
    {#if f.mode !== 'off'}
      <small id="tvsched-tz">{t('tvapp.sched.tz', { tz: data?.next_run?.tz || '' })}</small>
      {#if errs.time}<small id="tvsched-time-err" class="bad">{t(errs.time)}</small>{/if}
      <small id="tvsched-via-hint">{t(`tvapp.sched.viaHint.${f.via}`)}</small>
      {#if f.mode === 'weekly'}
        <fieldset bind:this={daysEl} class="days" class:bad={!!errs.days} aria-describedby={errs.days ? 'tvsched-days-err' : undefined}>
          <legend>{t('tvapp.sched.days')}</legend>
          {#each DAYS as d (d)}
            <label class="day"><input type="checkbox" checked={f.days.includes(d)}
                aria-label={dayName(d, locale(), 'long')} onchange={() => ((f.days = flipDay(f.days, d)), (errs.days = undefined))} /><span aria-hidden="true">{dayName(d, locale())}</span></label>
          {/each}
        </fieldset>
        {#if errs.days}<small id="tvsched-days-err" class="bad">{t(errs.days)}</small>{/if}
      {/if}
      <label class="chk"><input type="checkbox" bind:checked={f.approve} aria-describedby="tvsched-appr-hint" />{t('tvapp.sched.approve')}</label>
      <small id="tvsched-appr-hint">{t('tvapp.sched.approveHint')}</small>
    {/if}
    <div class="line">
      <button class="btn pri" type="submit" disabled={!!busy}>{busy === 'save' ? t('common.working') : t('tvapp.sched.save')}</button>
      <button class="btn" type="button" disabled={!!busy} onclick={runNow}>{busy === 'run' ? t('common.working') : t('tvapp.sched.runNow')}</button>
    </div>
  </form>
  <small>{#if nextLine}{t('tvapp.sched.next', { when: nextLine })} ({t(...until)}){:else}{t('tvapp.sched.noNext')}{/if}</small>
  {#if last}
    <small>{t(last.manual ? 'tvapp.sched.lastManual' : 'tvapp.sched.last', { date: when(data.last_run.at) })} {t(...last.sum)}</small>
    {#if last.skipped.length}
      <small>{t('tvapp.sched.skipped')} {last.skipped.map(([k, txt, n]) => `${k ? t(k) : txt} (${n})`).join(', ')}</small>
    {/if}
  {/if}
  <small>{t('tvapp.sched.runNowHint')}</small>
  <p class="msg" class:bad role="status">{msg}</p>
</div>

<style>
  /* same look as TvAppSettings.svelte (scoped styles) */
  small {
    color: var(--muted);
    font-size: 0.8rem;
  }
  small.bad {
    color: #ff8a80;
  }
  .row {
    display: flex;
    flex-direction: column;
    gap: 8px;
    padding: 12px 0;
    border-top: 1px solid var(--divider);
  }
  form {
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .line {
    display: flex;
    flex-wrap: wrap;
    align-items: flex-end;
    gap: 8px 12px;
  }
  .fld {
    display: flex;
    flex-direction: column;
    gap: 3px;
    font-size: 0.8rem;
    color: var(--muted);
  }
  select,
  input[type='time'] {
    font: inherit;
    font-size: 0.85rem;
    padding: 6px 10px;
    border-radius: 8px;
    border: 1px solid var(--border);
    background: var(--block);
    color: var(--text);
    max-width: 100%;
  }
  input[aria-invalid='true'],
  fieldset.bad {
    border-color: #ff8a80;
  }
  fieldset.days {
    display: flex;
    flex-wrap: wrap;
    gap: 6px 12px;
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 6px 10px 8px;
    margin: 0;
  }
  legend {
    font-size: 0.8rem;
    color: var(--muted);
    padding: 0 4px;
  }
  .day,
  .chk {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    font-size: 0.85rem;
    cursor: pointer;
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
  .btn:hover:not(:disabled) {
    background: var(--block-hover);
  }
  .btn:disabled {
    opacity: 0.5;
    cursor: default;
  }
  .btn.pri {
    background: var(--accent);
    border-color: var(--accent);
    color: var(--on-accent);
    font-weight: 600;
  }
  .msg {
    margin: 0;
    font-size: 0.8rem;
    color: var(--muted);
    min-height: 1em;
  }
  .msg.bad {
    color: #ff8a80;
  }
  :global(html.light) .msg.bad,
  :global(html.light) small.bad {
    color: #bf2727;
  }
</style>
