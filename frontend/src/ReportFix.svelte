<script>
  // dev139 Settings > Reports: the fixer of one report (own lazy chunk, opened by Reports.svelte on Fix).
  // name: edit box, prefilled. logo: Dispatcharr logo search (debounced) or a pasted http(s) URL. guide: EPG
  // search (debounced; "no data from source" hint when the guide has nothing for the channel). timeout / dead:
  // the channel's streams (one GET on open) with Zapp's failure marks; busy codes = "provider busy", such a
  // stream can only move to the bottom (never removed). onapply(body) runs the apply (Reports.svelte).
  import { onDestroy } from 'svelte';
  import { t } from './i18n.svelte.js';
  import { api, applyBody, fixOf, removeOk, searchUrl, debounce, errKey } from './report-core.js';

  let { it, onapply, oncancel } = $props();
  const kind = fixOf(it.kind);
  let name = $state(it.name || '');
  let url = $state('');
  let q = $state('');
  let hits = $state(null); // search results, null = nothing asked yet
  let streams = $state(null);
  let err = $state('');
  let running = $state(false);
  let seq = 0;

  async function search(text) {
    const u = searchUrl(kind === 'epg' ? 'epg' : 'logos', text);
    const my = ++seq;
    if (!u) return (hits = null);
    const r = await api('GET', u);
    if (my !== seq) return; // a newer query won
    hits = r.ok ? r.d?.items || [] : [];
    err = r.ok ? '' : t(errKey(r.status, r.d?.code), { error: r.d?.error || r.status });
  }
  const later = debounce(search);
  onDestroy(() => later.cancel());

  async function loadStreams() {
    const r = await api('GET', `/api/reports/${it.id}/streams`);
    streams = r.ok ? r.d?.streams || [] : [];
    if (!r.ok) err = t(errKey(r.status, r.d?.code), { error: r.d?.error || r.status });
  }
  if (kind === 'streams') loadStreams();

  async function go(action, v) {
    const body = applyBody(action, v);
    if (!body || running) return;
    running = true;
    err = '';
    const r = await onapply(body);
    running = false;
    if (r && !r.ok && r.d?.code !== 'changed') err = t(errKey(r.status, r.d?.code), { error: r.d?.error || r.status });
  }
  const failText = (f) => (f.busy ? t('report.busy') : t('report.failCode', { v: f.code ?? '?' }));
</script>

<div class="fix">
  {#if kind === 'name'}
    <label class="ln">
      <span>{t('report.fixName')}</span>
      <input type="text" maxlength="200" bind:value={name} onkeydown={(e) => e.key === 'Enter' && go('name', name)} />
    </label>
    <div class="acts">
      <button type="button" class="btn" disabled={running || !applyBody('name', name) || name.trim() === it.name} onclick={() => go('name', name)}>{t('report.apply')}</button>
      <button type="button" class="btn" onclick={oncancel}>{t('common.cancel')}</button>
    </div>
  {:else if kind === 'logo' || kind === 'epg'}
    {#if kind === 'epg' && it.facts?.noguide}<small class="warn">{t('report.noguideHint')}</small>{/if}
    <label class="ln">
      <span>{t(kind === 'epg' ? 'report.epgSearch' : 'report.logoSearch')}</span>
      <input type="search" bind:value={q} oninput={() => later(q)} autocomplete="off" />
    </label>
    {#if hits && !hits.length}<small>{t('report.noHits')}</small>{/if}
    {#if hits?.length}
      <ul class="hits">
        {#each hits as h (h.id)}
          <li>
            <button type="button" class="hit" disabled={running} onclick={() => go(kind, kind === 'epg' ? h.id : { logo_id: h.id })}>
              {#if kind === 'logo' && h.url}<img src={h.url} alt="" loading="lazy" decoding="async" onerror={(e) => (e.currentTarget.hidden = true)} />{/if}
              <span>{h.name}</span>
              {#if kind === 'epg'}<small>{[h.tvg_id, h.src].filter(Boolean).join(' · ')}</small>{/if}
            </button>
          </li>
        {/each}
      </ul>
    {/if}
    {#if kind === 'logo'}
      <label class="ln">
        <span>{t('report.logoUrl')}</span>
        <input type="url" bind:value={url} placeholder="https://" autocomplete="off" />
      </label>
      <div class="acts">
        <button type="button" class="btn" disabled={running || !applyBody('logo', { url })} onclick={() => go('logo', { url })}>{t('report.apply')}</button>
        <button type="button" class="btn" onclick={oncancel}>{t('common.cancel')}</button>
      </div>
    {:else}
      <div class="acts"><button type="button" class="btn" onclick={oncancel}>{t('common.cancel')}</button></div>
    {/if}
  {:else if kind === 'streams'}
    {#if streams === null}
      <small>{t('common.loading')}</small>
    {:else if !streams.length}
      <small>{t('report.noStreams')}</small>
    {:else}
      <ul class="hits">
        {#each streams as s, i (s.id)}
          <li class="st">
            <span class="sn">
              <b>{i + 1}. {s.name}</b>
              <small>{s.m3u || ''}{#if s.fail}&nbsp;· <i class:warn={!s.fail.busy}>{failText(s.fail)}</i>{/if}</small>
            </span>
            <span class="acts">
              <button type="button" class="btn" disabled={running || i === streams.length - 1} onclick={() => go('stream_bottom', s.id)}>{t('report.toBottom')}</button>
              {#if removeOk(s)}<button type="button" class="btn" disabled={running} onclick={() => go('stream_remove', s.id)}>{t('report.remove')}</button>{/if}
            </span>
          </li>
        {/each}
      </ul>
    {/if}
    <div class="acts"><button type="button" class="btn" onclick={oncancel}>{t('common.cancel')}</button></div>
  {/if}
  {#if err}<p class="msg" role="status">{err}</p>{/if}
</div>

<style>
  .fix {
    display: flex;
    flex-direction: column;
    gap: 6px;
    padding: 8px;
    border-top: 1px solid var(--border);
  }
  .ln {
    display: flex;
    flex-direction: column;
    gap: 4px;
    font-size: 0.85rem;
  }
  input {
    box-sizing: border-box;
    width: 100%;
    max-width: 420px;
    padding: 5px 8px;
    border-radius: 8px;
    border: 1px solid var(--border);
    background: var(--surface);
    color: var(--text);
    font: inherit;
    font-size: 0.85rem;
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
    gap: 2px;
    max-height: 260px;
    overflow-y: auto;
  }
  .hit {
    display: flex;
    align-items: center;
    gap: 8px;
    width: 100%;
    padding: 4px 8px;
    border: none;
    border-radius: 6px;
    background: transparent;
    color: var(--text);
    font: inherit;
    font-size: 0.85rem;
    text-align: left;
    cursor: pointer;
  }
  .hit:hover:not(:disabled) {
    background: var(--hover);
  }
  .hit img {
    width: 36px;
    height: 24px;
    object-fit: contain;
  }
  .st {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    padding: 4px 0;
  }
  .sn {
    display: flex;
    flex-direction: column;
    min-width: 0;
  }
  .sn b {
    font-size: 0.85rem;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .sn i {
    font-style: normal;
  }
  .acts {
    display: flex;
    flex-wrap: wrap;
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
  .btn:hover:not(:disabled) {
    background: var(--block-hover);
  }
  .btn:disabled {
    opacity: 0.4;
    cursor: default;
  }
  .btn:focus-visible,
  .hit:focus-visible,
  input:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 1px;
  }
  .msg {
    margin: 0;
    font-size: 0.8rem;
    color: #ff8a80;
  }
</style>
