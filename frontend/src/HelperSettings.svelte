<script>
  // Settings > ADB helper (lazy chunk, 1.1-dev9). Admins, web only, never kids (Settings.svelte gates it; the server
  // checks admin too). The helper is a small container on the LAN that installs the TV app by adb; Zapp only queues
  // jobs for it (Devices > Update via helper). This card: the helper token (create / rotate / revoke; the secret is
  // shown ONCE, kept only in this component's local state, cleared on Done or unmount, never stored anywhere),
  // helper status + its TV list, the job deadline (Settings helperDeadlineHours, debounced save), setup steps.
  // GET /api/helper once on mount, then every 10 s ONLY while the card is on screen and the tab is shown
  // (IntersectionObserver + visibilitychange); stops when scrolled away, hidden or unmounted.
  import { tick } from 'svelte';
  import { t } from './i18n.svelte.js';
  import { agoKey } from './tvapp.js';
  import { okHours, cardPollMs, connKey, tvLine, tokState, debounce, MIN_H, MAX_H, SAVE_MS } from './helper.js';

  let data = $state(null); // GET /api/helper answer (null while loading)
  let err = $state('');
  let msg = $state('');
  let bad = $state(false);
  let busy = $state(false);
  let arm = $state(''); // '' | 'rotate' | 'revoke' (inline confirm)
  let secret = $state(''); // shown once; local only
  let copied = $state(false);
  let hours = $state('');
  let hbad = $state(false);
  let hmsg = $state('');
  let devs = $state(null); // paired TVs {id, name} for the setup steps, fetched once when the steps are opened
  let secEl;
  let secretEl = $state(null); // inside {#if}: bound elements come and go
  let mainBtn = $state(null);
  let seen = false;
  let alive = true;
  let pollT = 0;
  let last = 0; // ms of the last load

  const fmt = (ts) => (ts ? new Date(ts * 1000).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' }) : t('helper.never'));
  const now = $derived(data?.now ?? Date.now() / 1000);
  const ts = $derived(tokState(data?.token, secret));
  const conn = $derived.by(() => {
    const k = connKey(data?.helper, now);
    return t(k[0], { seen: Array.isArray(k[1].seen) ? t(...k[1].seen) : '' });
  });

  async function load() {
    last = Date.now();
    try {
      const r = await fetch('/api/helper', { cache: 'no-store' });
      const j = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(j.error || `HTTP ${r.status}`);
      const first = !data;
      data = j;
      err = '';
      if (first || !save.pending()) hours = String(j.deadline_hours ?? 24);
    } catch (e) {
      err = t('common.failed', { error: e.message || e });
    }
  }

  // next refresh only while on screen + tab shown; coming back after > 10 s loads at once
  function schedule() {
    clearTimeout(pollT);
    const ms = alive ? cardPollMs(seen, document.hidden) : 0;
    if (!ms) return;
    pollT = setTimeout(refresh, Math.max(0, ms - (Date.now() - last)));
  }
  async function refresh() {
    await load();
    schedule();
  }

  $effect(() => {
    load();
    const vis = () => schedule();
    document.addEventListener('visibilitychange', vis);
    const io =
      typeof IntersectionObserver === 'function'
        ? new IntersectionObserver((e) => {
            seen = e.some((x) => x.isIntersecting);
            schedule();
          })
        : null;
    if (io && secEl) io.observe(secEl);
    return () => {
      alive = false;
      clearTimeout(pollT);
      save.cancel();
      io?.disconnect();
      document.removeEventListener('visibilitychange', vis);
      secret = ''; // never outlives the card
    };
  });

  const ok = (k) => {
    bad = false;
    msg = k ? t(k) : '';
  };
  const fail = (e) => {
    bad = true;
    msg = t('common.failed', { error: e?.message || e });
  };

  // create or rotate: the old token dies at once on the server
  async function make() {
    if (busy) return;
    busy = true;
    arm = '';
    try {
      const r = await fetch('/api/helper/token', { method: 'POST' });
      const j = await r.json().catch(() => ({}));
      if (!r.ok || typeof j.token !== 'string') throw new Error(j.error || `HTTP ${r.status}`);
      secret = j.token;
      copied = false;
      if (data) data.token = { exists: true, created: j.created ?? null, last_used: null };
      ok('helper.tok.madeMsg');
      tick().then(() => secretEl?.focus());
    } catch (e) {
      fail(e);
    }
    busy = false;
  }

  async function revoke() {
    if (busy) return;
    busy = true;
    arm = '';
    try {
      const r = await fetch('/api/helper/token', { method: 'DELETE' });
      if (!r.ok && r.status !== 404) throw new Error(`HTTP ${r.status}`);
      secret = '';
      if (data) data.token = { exists: false, created: null, last_used: null };
      ok('helper.tok.revoked');
    } catch (e) {
      fail(e);
    }
    busy = false;
    tick().then(() => mainBtn?.focus());
  }

  async function copy() {
    if (!secret) return;
    try {
      await navigator.clipboard.writeText(secret);
      copied = true;
    } catch {
      secretEl?.focus();
      secretEl?.select(); // fallback: selected, Ctrl+C
      try {
        copied = document.execCommand('copy');
      } catch {
        copied = false;
      }
    }
    msg = copied ? t('helper.tok.copied') : t('helper.tok.copyHint');
    bad = false;
  }

  function done() {
    secret = '';
    copied = false;
    ok('');
    tick().then(() => mainBtn?.focus());
  }

  async function putHours(n) {
    try {
      const r = await fetch('/api/settings', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ helperDeadlineHours: n }),
      });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      if (data) data.deadline_hours = n;
      hbad = false;
      hmsg = t('helper.dl.saved');
    } catch (e) {
      hbad = true;
      hmsg = t('common.failed', { error: e.message || e });
    }
  }
  const save = debounce(putHours, SAVE_MS);

  function onHours(e) {
    hours = e.currentTarget.value;
    const n = okHours(hours);
    hmsg = '';
    if (n == null) {
      save.cancel();
      hbad = true;
      hmsg = t('helper.dl.err', { min: MIN_H, max: MAX_H });
      return;
    }
    hbad = false;
    if (n !== data?.deadline_hours) save(n);
    else save.cancel();
  }

  // paired TVs with their ids (for tvs.json): one GET when the steps are first opened
  async function steps(e) {
    if (!e.currentTarget.open || devs) return;
    devs = [];
    try {
      const r = await fetch('/api/devices', { cache: 'no-store' });
      const j = await r.json().catch(() => ({}));
      if (r.ok && Array.isArray(j.devices)) devs = j.devices.map((d) => ({ id: d.id, name: d.name }));
    } catch {}
  }
</script>

<section bind:this={secEl} aria-labelledby="helper-h">
  <h2 id="helper-h">{t('helper.title')}</h2>
  <div class="row">
    <small>{t('helper.hint')}</small>
  </div>
  {#if !data}
    <div class="row"><small class:bad={!!err} role="status">{err || t('common.loading')}</small></div>
  {:else}
    <div class="row">
      <b>{t('helper.st.title')}</b>
      <p class="st" class:on={data.helper?.connected} aria-live="polite">
        <span aria-hidden="true" class="dot"></span>{conn}{#if data.helper?.version} · {t('helper.st.version', { v: data.helper.version })}{/if}
      </p>
      {#if data.helper?.tvs?.length}
        <ul class="tvs" aria-label={t('helper.tv.list')}>
          {#each data.helper.tvs as tv (tv.device_id)}
            {@const l = tvLine(tv, now)}
            <li>
              <span class="n">{tv.name || `#${tv.device_id}`}</span>
              <small class:bad={!tv.reachable}>{t(l.reach)}</small>
              <small>{t('helper.tv.adb', { when: t(...l.adb) })}</small>
              {#if tv.kind === 'fire'}<small>{t('helper.tv.fire')}</small>{/if}
            </li>
          {/each}
        </ul>
      {:else if data.helper?.last_seen}
        <small>{t('helper.tv.none')}</small>
      {/if}
      {#if err}<small class="bad">{err}</small>{/if}
    </div>
    <div class="row">
      <b>{t('helper.tok.title')}</b>
      {#if ts === 'none'}
        <small>{t('helper.tok.none')}</small>
      {:else}
        <small>{t('helper.tok.info', { created: fmt(data.token?.created), used: data.token?.last_used ? t(...agoKey(data.token.last_used, now)) : t('helper.never') })}</small>
      {/if}
      {#if ts === 'new'}
        <div class="secret">
          <label for="helper-secret">{t('helper.tok.secret')}</label>
          <div class="line">
            <input id="helper-secret" bind:this={secretEl} readonly value={secret} autocomplete="off" spellcheck="false"
              aria-describedby="helper-once" onfocus={(e) => e.currentTarget.select()} />
            <button class="btn" onclick={copy}>{t('helper.tok.copy')}</button>
            <button class="btn pri" onclick={done}>{t('helper.tok.done')}</button>
          </div>
          <small id="helper-once" class="warn">{t('helper.tok.once')}</small>
        </div>
      {/if}
      <div class="line">
        {#if arm}
          <span class="msg bad">{t(arm === 'rotate' ? 'helper.tok.confirmRotate' : 'helper.tok.confirmRevoke')}</span>
          <button class="btn danger" disabled={busy} onclick={arm === 'rotate' ? make : revoke}>
            {t(arm === 'rotate' ? 'helper.tok.yesRotate' : 'helper.tok.yesRevoke')}
          </button>
          <button class="btn" onclick={() => (arm = '')}>{t('common.cancel')}</button>
        {:else if ts === 'none'}
          <button class="btn pri" bind:this={mainBtn} disabled={busy} onclick={make}>{t('helper.tok.create')}</button>
        {:else}
          <button class="btn" bind:this={mainBtn} disabled={busy} onclick={() => (arm = 'rotate')}>{t('helper.tok.rotate')}</button>
          <button class="btn danger" disabled={busy} onclick={() => (arm = 'revoke')}>{t('helper.tok.revoke')}</button>
        {/if}
      </div>
      <p class="msg" class:bad role="status">{msg}</p>
    </div>
    <div class="row">
      <label for="helper-dl"><b>{t('helper.dl.title')}</b></label>
      <div class="line">
        <input id="helper-dl" class="num" type="number" min={MIN_H} max={MAX_H} step="1" inputmode="numeric" value={hours}
          aria-invalid={hbad && okHours(hours) == null} aria-describedby="helper-dl-hint" oninput={onHours} />
        <small>{t('helper.dl.unit')}</small>
      </div>
      <small id="helper-dl-hint">{t('helper.dl.hint')}</small>
      <p class="msg" class:bad={hbad} role="status">{hmsg}</p>
    </div>
    <div class="row">
      <details ontoggle={steps}>
        <summary>{t('helper.setup.title')}</summary>
        <ol>
          <li>{t('helper.setup.s1')}</li>
          <li>{t('helper.setup.s2')}</li>
          <li>
            {t('helper.setup.s3')}
            {#if devs === null || !devs.length}
              {#if devs}<small>{t('helper.setup.noTvs')}</small>{/if}
            {:else}
              <ul class="ids">
                {#each devs as d (d.id)}<li><code>{d.id}</code> {d.name}</li>{/each}
              </ul>
            {/if}
          </li>
          <li>{t('helper.setup.s4')}</li>
          <li>{t('helper.setup.s5')}</li>
        </ol>
        <small>{t('helper.setup.more')} <code>tools/adb-helper/README.md</code></small>
      </details>
    </div>
  {/if}
</section>

<style>
  /* same look as TvAppSettings.svelte / Devices.svelte (scoped styles) */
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
  small {
    color: var(--muted);
    font-size: 0.8rem;
  }
  .row {
    display: flex;
    flex-direction: column;
    gap: 8px;
    padding: 12px 0;
  }
  .row + .row {
    border-top: 1px solid var(--divider);
  }
  .line {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px;
  }
  .st {
    display: flex;
    align-items: center;
    gap: 6px;
    margin: 0;
    font-size: 0.85rem;
  }
  .dot {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    border: 1px solid var(--muted);
    box-sizing: border-box;
    flex: none;
  }
  .st.on .dot {
    background: #66bb6a;
    border-color: #66bb6a;
  }
  ul.tvs,
  ul.ids {
    list-style: none;
    margin: 0;
    padding: 0;
  }
  ul.tvs li {
    display: flex;
    flex-wrap: wrap;
    align-items: baseline;
    gap: 2px 10px;
    padding: 4px 0;
    border-top: 1px solid var(--divider);
  }
  .n {
    font-size: 0.85rem;
  }
  .secret {
    display: flex;
    flex-direction: column;
    gap: 6px;
    padding: 10px 12px;
    border-radius: 8px;
    background: var(--block);
    border: 1px solid var(--accent);
  }
  .secret label {
    font-size: 0.85rem;
  }
  input {
    font: inherit;
    font-size: 0.85rem;
    padding: 6px 10px;
    border-radius: 8px;
    border: 1px solid var(--border);
    background: var(--block);
    color: var(--text);
    max-width: 100%;
    box-sizing: border-box;
  }
  #helper-secret {
    width: 26em;
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  }
  input.num {
    width: 6em;
  }
  details summary {
    cursor: pointer;
    font-size: 0.85rem;
    color: var(--muted);
  }
  ol {
    margin: 8px 0;
    padding-left: 20px;
    font-size: 0.85rem;
    display: flex;
    flex-direction: column;
    gap: 4px;
  }
  code {
    font-size: 0.8rem;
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
  .btn.danger,
  small.bad,
  .msg.bad {
    color: #ff8a80;
  }
  small.warn {
    color: #ffb74d;
  }
  .msg {
    margin: 0;
    font-size: 0.8rem;
    color: var(--muted);
    min-height: 1em;
  }
  :global(html.light) .btn.danger,
  :global(html.light) .msg.bad,
  :global(html.light) small.bad {
    color: #bf2727;
  }
  :global(html.light) small.warn {
    color: #935400;
  }
</style>
