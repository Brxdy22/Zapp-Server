<script>
  // dev139 Settings > Reports (admins, web only; lazy chunk, strings 'report'). The "Report a problem" queue:
  // one GET on open and again only when the open count of the existing /api/sync poll changes (S.rep, no
  // request of its own). Per row: Fix (ReportFix.svelte, own lazy chunk: name box, logo / EPG search, stream
  // list), Dismiss, Undo (asks again when the channel changed since the fix). Guards: channel 5000+ and
  // Teamarr channels are never edited here. All writes are server-side (reports.py) with an undo snapshot.
  import { untrack } from 'svelte';
  import { t, locale } from './i18n.svelte.js';
  import { S as SY } from './data.svelte.js';
  import { api, listUrl, guardKey, canApply, errKey, agoOf } from './report-core.js';

  let st = $state('open'); // filter: open | all
  let items = $state(null); // null while loading
  let msg = $state('');
  let fixId = $state(null); // the row whose fixer is open
  let ask = $state(null); // id whose Undo needs a second OK (channel changed since)
  let busy = $state(0); // id of the row a write runs for
  let seq = 0;

  async function load() {
    const my = ++seq;
    const r = await api('GET', listUrl(st));
    if (my !== seq) return;
    if (!r.ok) {
      items = items || [];
      msg = t(errKey(r.status, r.d?.code), { error: r.d?.error || r.status });
      return;
    }
    msg = '';
    items = r.d?.items || [];
  }
  // first load + again when the count the status poll carries changes (a new report, a fix on another tab)
  $effect(() => {
    void SY.rep;
    void st;
    untrack(load);
  });

  function put(it) {
    if (!it || !items) return;
    const i = items.findIndex((x) => x.id === it.id);
    if (i >= 0) items[i] = it;
  }
  async function write(it, path, body) {
    busy = it.id;
    msg = '';
    const r = await api('POST', `/api/reports/${it.id}/${path}`, body);
    busy = 0;
    if (r.ok) {
      put(r.d?.item);
      return r;
    }
    if (path === 'undo' && r.d?.code === 'changed' && !body?.force) {
      ask = it.id;
      return r;
    }
    if (path !== 'apply') msg = t(errKey(r.status, r.d?.code), { error: r.d?.error || r.status }); // apply: the fixer shows it
    return r;
  }
  const dismiss = (it) => write(it, 'dismiss');
  async function undo(it, force = false) {
    ask = null;
    await write(it, 'undo', force ? { force: true } : {});
  }
  // ReportFix asks for this: apply, then close the fixer on success
  async function apply(it, body) {
    const r = await write(it, 'apply', body);
    if (r.ok) fixId = null;
    return r;
  }

  let rtf = $derived(new Intl.RelativeTimeFormat(locale(), { numeric: 'auto' }));
  const when = (s) => rtf.format(...agoOf(s));
  const facts = (it) => it.facts || {};
</script>

<section aria-labelledby="rep-h" class="rep">
  <h2 id="rep-h">{t('report.adminTitle')}{#if SY.rep > 0}<b class="cnt">{SY.rep}</b>{/if}</h2>
  <div class="row">
    <small>{t('report.adminHint')}</small>
    <small class="warn">{t('report.lineupWarn')}</small>
    <div class="seg" role="group" aria-label={t('report.filter')}>
      {#each ['open', 'all'] as v (v)}
        <button type="button" class="btn" class:on={st === v} aria-pressed={st === v} onclick={() => (st = v)}>{t(`report.st.${v}`)}</button>
      {/each}
    </div>
    {#if items === null}
      <small>{t('common.loading')}</small>
    {:else if !items.length}
      <small>{t(st === 'open' ? 'report.emptyOpen' : 'report.empty')}</small>
    {:else}
      <ul>
        {#each items as it (it.id)}
          {@const f = facts(it)}
          {@const g = guardKey(it.guard)}
          <li class:done={it.status !== 'open'}>
            <div class="head">
              <span class="logo">{#if it.logo}<img src={it.logo} alt="" decoding="async" loading="lazy" onerror={(e) => (e.currentTarget.hidden = true)} />{/if}</span>
              <span class="who">
                <b>{it.num != null ? `${it.num} ` : ''}{it.name}</b>
                <small>
                  {t(`report.kind.${it.kind}`)}{#if it.n > 1}&nbsp;×{it.n}{/if} · {when(it.updated)} · {it.by}{#if it.kid}&nbsp;<i class="tag">{t('report.kid')}</i>{/if}
                  {#if it.status !== 'open'}&nbsp;<i class="tag">{t(`report.status.${it.status}`)}</i>{/if}
                </small>
              </span>
            </div>
            {#if it.note}<p class="note">“{it.note}”</p>{/if}
            <ul class="facts">
              {#if f.prog}<li>{t('report.f.prog', { v: f.prog })}</li>{/if}
              {#if f.noguide}<li class="warn">{t('report.f.noguide')}</li>{/if}
              {#if f.src}<li>{t('report.f.src', { v: f.src })}</li>{/if}
              {#if f.err}<li>{f.busy ? t('report.busy') : t('report.f.err', { v: f.err })}</li>{/if}
              {#if f.eng}<li>{t('report.f.eng', { v: f.eng })}</li>{/if}
              {#if f.fails?.length}<li>{t('report.f.fails', { n: f.fails.length, busy: f.fails.filter((x) => x.busy).length })}</li>{/if}
            </ul>
            {#if it.action}<small>{t('report.applied', { v: it.action })}</small>{/if}
            {#if g}<small class="warn">{t(g)}</small>{/if}
            <div class="acts">
              {#if canApply(it)}
                <button type="button" class="btn" disabled={busy === it.id} aria-expanded={fixId === it.id} onclick={() => (fixId = fixId === it.id ? null : it.id)}>{t('report.fix')}</button>
              {:else if g}
                <button type="button" class="btn" disabled>{t(it.guard === 'teamarr' ? 'report.inTeamarr' : 'report.fix')}</button>
              {/if}
              {#if it.status === 'open'}<button type="button" class="btn" disabled={busy === it.id} onclick={() => dismiss(it)}>{t('report.dismiss')}</button>{/if}
              {#if it.can_undo}<button type="button" class="btn" disabled={busy === it.id} onclick={() => undo(it)}>{t('report.undo')}</button>{/if}
            </div>
            {#if ask === it.id}
              <div class="ask" role="alert">
                <small>{t('report.changedAsk')}</small>
                <button type="button" class="btn" onclick={() => undo(it, true)}>{t('report.undoAnyway')}</button>
                <button type="button" class="btn" onclick={() => (ask = null)}>{t('common.cancel')}</button>
              </div>
            {/if}
            {#if fixId === it.id}
              {#await import('./ReportFix.svelte') then M}<M.default {it} onapply={(body) => apply(it, body)} oncancel={() => (fixId = null)} />{/await}
            {/if}
          </li>
        {/each}
      </ul>
    {/if}
    {#if msg}<p class="msg bad" role="status">{msg}</p>{/if}
  </div>
</section>

<style>
  /* same look as Settings.svelte / EpgOffset.svelte (scoped styles) */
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
  .cnt {
    margin-left: 8px;
    padding: 0 6px;
    border-radius: 8px;
    background: var(--accent);
    color: #fff;
    letter-spacing: 0;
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
  .warn {
    color: #ffb74d;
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
    flex-direction: column;
    gap: 4px;
    padding: 8px;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: var(--block);
    min-width: 0;
  }
  li.done {
    opacity: 0.75;
  }
  .head {
    display: flex;
    align-items: center;
    gap: 10px;
    min-width: 0;
  }
  .logo {
    flex: none;
    width: 40px;
    height: 28px;
    display: flex;
    align-items: center;
    justify-content: center;
  }
  .logo img {
    max-width: 100%;
    max-height: 100%;
    object-fit: contain;
  }
  .who {
    display: flex;
    flex-direction: column;
    min-width: 0;
  }
  .who b {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .tag {
    font-style: normal;
    padding: 0 6px;
    border-radius: 6px;
    border: 1px solid var(--border);
  }
  .note {
    margin: 0;
    font-size: 0.85rem;
  }
  .facts {
    gap: 0;
    font-size: 0.8rem;
    color: var(--muted);
  }
  .facts li {
    border: 0;
    padding: 0;
    background: none;
  }
  .acts,
  .ask,
  .seg {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px;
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
  .btn.on {
    border-color: var(--accent);
  }
  .btn:hover:not(:disabled) {
    background: var(--block-hover);
  }
  .btn:disabled {
    opacity: 0.4;
    cursor: default;
  }
  .btn:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 1px;
  }
  .msg {
    margin: 0;
    font-size: 0.8rem;
  }
  .msg.bad {
    color: #ff8a80;
  }
</style>
