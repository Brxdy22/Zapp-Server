<script>
  // TV pairing. Two uses, one lazy chunk:
  //  - Settings > Devices: approve a code by hand, list paired devices, revoke one / all.
  //  - #/pair?code=XXXXXX page (the TV's QR opens it): code prefilled, approve only (page = true).
  // Nothing runs until this chunk mounts; the device list is fetched once on mount (Settings only).
  // 1.1-dev4 TV app updates: per row installed -> available version, Update (POST), the TV's status; Update all.
  // 1.1-dev6 progress: per row UpdateProgress.svelte (lazy, only once a row has an update run / history). Polls the
  // light GET /api/devices/updates ONLY while an update is under way and the page is visible: 2 s while a TV
  // answers, 30 s while only silent ("no response") TVs wait, none when idle or hidden (tvapp.js pollMs).
  // Reloads the full list once when Settings > TV app uploads or removes an APK ('zapp:tvapp' event).
  // 1.1-dev7: every row always has its own control (Update to X / Up to date / no APK hint, tvapp.js rowCtl), one TV
  // at a time, independent of Update all. A TV that waits in awaiting-approval gets Approve install + Cancel (and
  // Approve all with 2+); Cancel also on any running update. No new timers: the 2 s poll above covers the wait.
  // 1.1-dev8: true state. Each row shows "last seen <relative>" (server clock, refreshed on load / poll / tab shown)
  // and, when a newer APK exists or an update is open and the TV has been silent > 10 min, an "Unconfirmed" line
  // (the version is only what the TV last reported; Zapp cannot reach TVs, nothing here pings them). Polls drop rows
  // of devices the server no longer has and reload the list once when a new (re-paired) device shows up.
  // 1.1-dev9 ADB helper: "Update via helper" per row (only with a helper token; off with a reason when the helper is
  // offline, the TV is not in its list or nothing newer is stored; tvapp.js helperBtn). Same poll: 10 s while a
  // helper run is queued / waits for the TV, 2 s while it installs / waits for the check-in (tvapp.js pollMs).
  // 1.1-dev11: Settings mode is the "TVs" pane of Settings > TVs and updates (TvsSection.svelte): no card / heading of
  // its own; "Pair a TV" opens the same pair form inline. Each load / poll sends a 'zapp:devices' window event (the
  // data it already has, no extra request) so the section's status line stays current.
  import { tick as nextTick } from 'svelte';
  import { t, tp } from './i18n.svelte.js';
  import { P } from './profiles.svelte.js';
  import { secs } from './ffmetric.js'; // 1.2.1-dev1 first-frame line
  import { pending, allCounts, srvCounts, pollMs, batchKey, rowCtl, needsApproval, approvalCount, agoKey, unconfirmed, mergeUpdates, helperBtn, showAppLine } from './tvapp.js';

  let { page = false, code: code0 = '' } = $props();
  const AL = /[^ABCDEFGHJKMNPQRSTUVWXYZ23456789]/g; // server alphabet (no 0/O/1/I/L)
  const clean = (v) => (v || '').toUpperCase().replace(AL, '').slice(0, 6);

  let code = $state(clean(code0));
  let name = $state('');
  let busy = $state(false);
  let msg = $state('');
  let bad = $state(false);
  let wait = $state(0);
  let list = $state(null); // null until loaded (Settings only)
  let tvApp = $state(''); // TV app version built with this server (dev68+)
  let stored = $state(null); // newest stored APK version (null: none stored)
  let approveMode = $state('on'); // Settings tvAppApprove
  let confirmAll = $state(false);
  let updBusy = $state(''); // device id being asked, or 'all'
  let updMsg = $state('');
  let updBad = $state(false);
  let tick = 0;
  let pollT = 0;
  let srv = null; // {active, stale, hfast, hslow} from the last updates poll (null: count from the list)
  let helper = $state(null); // {token, connected, last_seen, version} (1.1-dev9 ADB helper; null: old server)
  let batch = $state(null); // last Update all summary
  let UP = $state(null); // UpdateProgress component, imported on first need
  let alive = true;
  let skew = 0; // server clock - browser clock (s), from GET /api/devices now
  let nowS = $state(Date.now() / 1000); // "now" for the relative times (no ticking timer: refreshed on load / poll / show)
  const stamp = (srvNow) => {
    if (Number.isFinite(srvNow)) skew = srvNow - Date.now() / 1000;
    nowS = Date.now() / 1000 + skew;
  };
  let tvCfg = $state(null); // 1.1.4-dev1: {default, builtin, fields} from GET /api/devices (old server: none)
  const TVM = typeof document !== 'undefined' && document.documentElement.classList.contains('tv'); // never on TV
  let nameEl;
  let prof = $state(P.active); // profile the new TV signs in as (select shown with 2+ profiles)
  let pairOpen = $state(false); // 1.1-dev11: Settings mode, pair form shown inline after "Pair a TV"
  let pairBtn = $state(null);
  let codeEl = $state(null);
  const emit = (j) => window.dispatchEvent(new CustomEvent('zapp:devices', { detail: j }));
  const multi = $derived(P.list.length > 1);
  const pname = (id) => P.list.find((p) => p.id === id)?.name || '';

  $effect(() => {
    if (!page) load();
    else if (code.length === 6) nameEl?.focus();
    return () => clearInterval(tick);
  });

  $effect(() => {
    if (page) return;
    const vis = () => (document.hidden ? clearTimeout(pollT) : (stamp(), schedule(true)));
    const again = () => load();
    document.addEventListener('visibilitychange', vis);
    window.addEventListener('zapp:tvapp', again);
    return () => {
      alive = false;
      clearTimeout(pollT);
      document.removeEventListener('visibilitychange', vis);
      window.removeEventListener('zapp:tvapp', again);
    };
  });

  // next poll only while an update is on its way (no polling otherwise); now = poll at once (tab shown again)
  function schedule(now = false) {
    clearTimeout(pollT);
    if (!alive || page || TVM) return;
    const ms = pollMs(srv || allCounts(list), document.hidden);
    if (ms) pollT = setTimeout(poll, now ? 0 : ms);
  }

  function need() {
    if (!UP && !TVM && list?.some((d) => d.status || d.requested || d.hist?.length))
      import('./UpdateProgress.svelte').then((m) => (UP = m.default));
  }

  async function load() {
    try {
      const r = await fetch('/api/devices', { cache: 'no-store' });
      if (r.ok) {
        const j = await r.json();
        list = j.devices;
        tvApp = j.tv_app || '';
        stored = j.stored ?? null;
        approveMode = j.approve || 'on';
        batch = j.batch || null;
        helper = j.helper ?? null;
        tvCfg = j.tv_config ?? null; // 1.1.4-dev1 server-pushed TV config (TvConfig.svelte)
        srv = null;
        stamp(j.now);
        need();
        emit({ devices: list, helper, ...('schedule' in j ? { schedule: j.schedule } : {}) });
      }
    } catch {}
    schedule();
  }

  // light poll: progress fields only, merged into the rows (names / profiles stay from the full list)
  async function poll() {
    try {
      const r = await fetch('/api/devices/updates', { cache: 'no-store' });
      if (r.ok && list) {
        const j = await r.json();
        const m = mergeUpdates(list, j);
        list = m.list;
        if (m.fresh) return load(); // a device the list lacks (re-paired elsewhere): names / profiles need the full list
        batch = j.batch || null;
        if (m.helper !== undefined) helper = m.helper;
        stamp(j.now);
        stored = j.stored ?? null;
        if (j.approve) approveMode = j.approve;
        srv = srvCounts(j, list);
        need();
        emit({ devices: list, helper });
      } else srv = { active: 0, stale: 0 }; // 403 / error: stop
    } catch {
      srv = { active: 0, stale: 1 }; // network blip: slow retry only
    }
    schedule();
  }

  // how = 'update' (the TV fetches the APK) | 'helper-update' (1.1-dev9: the ADB helper installs it)
  async function update(id, how = 'update') {
    if (updBusy) return;
    updBusy = id ?? 'all';
    updMsg = '';
    try {
      const r = await fetch(id == null ? '/api/devices/update-all' : `/api/devices/${id}/${how}`, { method: 'POST' });
      const j = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(j.error || `HTTP ${r.status}`);
      updBad = false;
      if (id == null) {
        updMsg = tp('devices.upd.askedAll', j.requested ?? 0);
        await load();
      } else if (j.device) {
        list = list.map((x) => (x.id === id ? { ...x, ...j.device } : x));
        srv = null;
        need();
        schedule();
      }
    } catch (e) {
      updBad = true;
      updMsg = t('common.failed', { error: e.message || e });
    }
    updBusy = '';
  }

  // 1.1-dev7 approve / cancel one TV (act = 'approve' | 'cancel'), approve all waiting TVs
  async function act(id, act) {
    if (updBusy) return;
    updBusy = id;
    updMsg = '';
    try {
      const r = await fetch(`/api/devices/${id}/${act}`, { method: 'POST' });
      const j = await r.json().catch(() => ({}));
      if (r.status === 409) await load(); // the TV moved on meanwhile: show where it is now
      else if (!r.ok) throw new Error(j.error || `HTTP ${r.status}`);
      else if (j.device) {
        list = list.map((x) => (x.id === id ? { ...x, ...j.device } : x));
        srv = null;
        need();
        schedule();
      }
      updBad = false;
    } catch (e) {
      updBad = true;
      updMsg = t('common.failed', { error: e.message || e });
    }
    updBusy = '';
  }

  async function approveAll() {
    if (updBusy) return;
    updBusy = 'all';
    try {
      const r = await fetch('/api/devices/approve-all', { method: 'POST' });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      await load();
    } catch (e) {
      updBad = true;
      updMsg = t('common.failed', { error: e.message || e });
    }
    updBusy = '';
  }

  const waitN = $derived(approvalCount(list, approveMode));

  const batchLine = $derived.by(() => {
    const k = batchKey(batch);
    return k ? t(k[0], k[1]) : '';
  });

  function countdown(s) {
    wait = s;
    clearInterval(tick);
    tick = setInterval(() => --wait <= 0 && clearInterval(tick), 1000);
  }

  async function approve(e) {
    e.preventDefault();
    if (busy || wait > 0 || code.length !== 6) return;
    busy = true;
    msg = '';
    try {
      const r = await fetch('/api/device/pair/approve', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ code, name: name.trim() || 'TV', ...(multi ? { profile: prof } : {}) }),
      });
      const d = await r.json().catch(() => ({}));
      if (r.ok) {
        bad = false;
        msg = t('devices.paired', { name: d.device.name }) + (multi ? ' ' + t('profiles.deviceAs', { name: pname(d.device.profile) }) : '');
        code = name = '';
        if (!page) {
          list = [d.device, ...(list || [])];
          emit({ devices: list, helper });
        }
      } else {
        bad = true;
        if (r.status === 429) countdown(d.wait || 5);
        msg =
          r.status === 429
            ? t('devices.tooMany')
            : r.status === 404
              ? t('devices.unknown')
              : d.error || t('common.failedHttp', { status: r.status });
      }
    } catch {
      bad = true;
      msg = t('common.unreachable');
    }
    busy = false;
  }

  async function revoke(id) {
    const r = await fetch(id == null ? '/api/devices' : `/api/devices/${id}`, { method: 'DELETE' }).catch(() => null);
    if (r && (r.ok || r.status === 404)) {
      list = id == null ? [] : list.filter((x) => x.id !== id);
      emit({ devices: list, helper });
    }
    confirmAll = false;
  }

  async function setProf(d, id) {
    const r = await fetch(`/api/devices/${d.id}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ profile: id }),
    }).catch(() => null);
    if (r && r.ok) list = list.map((x) => (x.id === d.id ? { ...x, profile: id } : x));
  }

  const fmt = (ts) =>
    ts ? new Date(ts * 1000).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' }) : t('devices.never');
</script>

{#snippet form()}
  <form onsubmit={approve}>
    <input bind:this={codeEl} class="code" aria-label={t('devices.codeAria')} placeholder={t('devices.codePlaceholder')} autocomplete="off" autocapitalize="characters"
      spellcheck="false" maxlength="7" bind:value={code} oninput={() => (code = clean(code))} />
    <input bind:this={nameEl} aria-label={t('devices.nameAria')} placeholder={t('devices.namePlaceholder')} maxlength="40" bind:value={name} />
    {#if multi}
      <select aria-label={t('profiles.deviceProfile')} title={t('profiles.deviceProfile')} bind:value={prof}>
        {#each P.list as p (p.id)}<option value={p.id}>{p.name}</option>{/each}
      </select>
    {/if}
    <button class="btn pri" type="submit" disabled={busy || wait > 0 || code.length !== 6}>
      {busy ? t('devices.pairing') : t('devices.pair')}
    </button>
  </form>
  <p class="msg" class:bad role="status">{msg}{wait > 0 ? t('common.tryAgainIn', { s: wait }) : ''}</p>
{/snippet}

{#if page}
  <div class="pair">
    <section>
      <h1>{t('devices.pairTv')}</h1>
      <p class="hint">{t('devices.pageHint')}</p>
      {@render form()}
      <a class="link" href="#/settings">{t('devices.manage')}</a>
    </section>
  </div>
{:else}
  <div class="emb">
    <div class="row">
      <div class="lbl">
        <b>{t('devices.pairTv')}</b><small>{t('devices.pairHint')}</small>
      </div>
      {#if pairOpen}
        {@render form()}
        <button class="btn" type="button" onclick={() => ((pairOpen = false), nextTick().then(() => pairBtn?.focus()))}>{t('common.cancel')}</button>
      {:else}
        <button class="btn pri" type="button" bind:this={pairBtn} aria-expanded="false"
          onclick={() => ((pairOpen = true), nextTick().then(() => codeEl?.focus()))}>{t('devices.pairTv')}</button>
      {/if}
    </div>
    <div class="row col">
      <div class="lbl"><b>{t('devices.list')}</b><small>{t('devices.listHint')}</small><small>{t('devices.reportHint')}</small></div>
      {#if list === null}
        <small>{t('common.loading')}</small>
      {:else if !list.length}
        <small>{t('devices.none')}</small>
      {:else}
        {#if waitN > 1 && !TVM}
          <div class="act top">
            <small class="uh">{t('devices.upd.alsoTv')}</small>
            <button class="btn pri" disabled={!!updBusy} onclick={approveAll}>{t('devices.upd.approveAll', { n: waitN })}</button>
          </div>
        {/if}
        <ul>
          {#each list as d (d.id)}
            {@const c = rowCtl(d, stored)}
            {@const ask = !TVM && needsApproval(d, approveMode)}
            {@const unc = !TVM && unconfirmed(d, nowS)}
            {@const upShown = !!UP && !TVM && !!(d.status || d.requested || d.hist?.length)}
            <li class:ask>
              <div class="dn">
                <b>{d.name}</b><small>{t('devices.added', { added: fmt(d.created) })} · <span title={fmt(d.last_seen)}>{t('devices.lastSeen', { seen: t(...agoKey(d.last_seen, nowS)) })}</span></small>
                {#if showAppLine(d, upShown)}
                  <small class:old={d.old && !d.available}>
                    {d.app ? t('devices.upd.installedApp', { v: d.app }) : t('devices.upd.unknownApp')}{#if d.old && !d.available && !stored} · {t('devices.appOld', { v: tvApp })}{/if}
                  </small>
                {/if}
                {#if unc}<small class="unc">{t('devices.unconfirmed')}</small>{/if}
                {#if d.ff?.length}<small title={t('devices.ff.hint')}>{t('devices.ff.title')}: {d.ff.map((x) => t('devices.ff.part', { what: t(`devices.ff.${x.kind}`), eng: t(`devices.ff.${x.eng}`), p50: secs(x.p50), p90: secs(x.p90), n: x.n })).join(' · ')}</small>{/if}
                {#if ask}
                  <div class="appr" aria-live="polite">
                    <b>{t('devices.upd.ready', { name: d.name })}</b>
                    <div class="btns">
                      <button class="btn pri" disabled={!!updBusy} aria-label={t('devices.upd.approveAria', { name: d.name })}
                        onclick={() => act(d.id, 'approve')}>{t('devices.upd.approve')}</button>
                      <button class="btn" disabled={!!updBusy} aria-label={t('devices.upd.cancelAria', { name: d.name })}
                        onclick={() => act(d.id, 'cancel')}>{t('devices.upd.cancel')}</button>
                    </div>
                    <small>{t('devices.upd.alsoTv')}</small>
                  </div>
                {/if}
                {#if upShown}<UP {d} now={nowS} busy={!!updBusy} onretry={() => update(d.id, d.status?.helper ? 'helper-update' : 'update')} />{/if}
              </div>
              {#if !TVM}
                {@const hb = helperBtn(d, helper)}
                <div class="ctl">
                  {#if c.kind === 'update'}
                    <button class="btn pri" disabled={!!updBusy} aria-label={t('devices.upd.updateAria', { name: d.name, v: c.v })}
                      onclick={() => update(d.id)}>{t('devices.upd.updateTo', { v: c.v })}</button>
                  {:else if c.kind === 'run'}
                    {#if !ask}<button class="btn" disabled={!!updBusy} aria-label={t('devices.upd.cancelAria', { name: d.name })}
                        onclick={() => act(d.id, 'cancel')}>{t('devices.upd.cancel')}</button>{/if}
                  {:else if c.kind === 'nostore'}
                    <small class="nost">{t('devices.upd.noStore')}</small>
                  {:else}
                    <button class="btn" disabled title={c.kind === 'unknown' ? t('devices.upd.unknownApp') : undefined}>
                      {c.kind === 'unknown' ? t('devices.upd.update') : t('devices.upd.upToDate')}
                    </button>
                  {/if}
                  {#if hb.show}
                    <button class="btn" aria-disabled={hb.ok ? undefined : 'true'} title={hb.ok ? undefined : t(hb.why)}
                      aria-describedby={hb.ok ? undefined : `hw${d.id}`} aria-label={t('devices.upd.h.btnAria', { name: d.name })}
                      disabled={!!updBusy} onclick={() => hb.ok && update(d.id, 'helper-update')}>{t('devices.upd.h.btn')}</button>
                    {#if !hb.ok}<span class="sr" id="hw{d.id}">{t(hb.why)}</span>{/if}
                  {/if}
                </div>
              {/if}
              {#if multi}
                <select aria-label={t('profiles.deviceProfileOf', { name: d.name })} value={d.profile || 1}
                  onchange={(e) => setProf(d, Number(e.currentTarget.value))}>
                  {#each P.list as p (p.id)}<option value={p.id}>{p.name}</option>{/each}
                </select>
              {/if}
              <button class="btn danger" onclick={() => revoke(d.id)}>{t('devices.revoke')}</button>
            </li>
          {/each}
        </ul>
        <!-- 1.1.4-dev1: TV config, all-TVs default + per-TV override (lazy chunk, web only) -->
        {#if tvCfg && !TVM}{#await import('./TvConfig.svelte') then M}<M.default devs={list} cfg={tvCfg} />{/await}{/if}
        {#if batchLine && !TVM}<p class="batch" class:bad={batch?.failed > 0} role="status">{batchLine}</p>{/if}
        {#if updMsg}<p class="msg" class:bad={updBad} role="status">{updMsg}</p>{/if}
        {#if list.some((d) => d.available)}
          <div class="act">
            <small class="uh">{t('devices.upd.hint')}</small>
            <button class="btn" disabled={!!updBusy} onclick={() => update(null)}>{t('devices.upd.all')}</button>
          </div>
        {/if}
        <div class="act">
          {#if confirmAll}
            <span class="msg bad">{t('devices.confirmAll')}</span>
            <button class="btn danger" onclick={() => revoke(null)}>{t('devices.yesAll')}</button>
            <button class="btn" onclick={() => (confirmAll = false)}>{t('common.cancel')}</button>
          {:else}
            <button class="btn danger" onclick={() => (confirmAll = true)}>{t('devices.revokeAll')}</button>
          {/if}
        </div>
      {/if}
    </div>
  </div>
{/if}

<style>
  /* same look as Settings.svelte / AuthSettings.svelte (scoped styles) */
  section {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    padding: 4px 16px;
    margin-bottom: 18px;
  }
  .pair {
    height: 100%;
    overflow-y: auto;
    padding: 4px 8px 32px;
    box-sizing: border-box;
    max-width: 560px;
  }
  .pair section {
    padding: 8px 20px 20px;
  }
  h1 {
    margin: 12px 0 6px;
    font-size: 1.5rem;
  }
  .hint,
  small {
    color: var(--muted);
    font-size: 0.8rem;
  }
  .hint {
    font-size: 0.9rem;
    margin: 0 0 14px;
  }
  .row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 8px 16px;
    padding: 12px 0;
  }
  .row + .row {
    border-top: 1px solid var(--divider);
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
    flex: none; /* column row: the 260px basis would become a height */
  }
  form {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px;
    max-width: 100%;
  }
  .pair form {
    flex-direction: column;
    align-items: stretch;
  }
  input {
    font: inherit;
    font-size: 0.85rem;
    padding: 6px 10px;
    border-radius: 8px;
    border: 1px solid var(--border);
    background: var(--block);
    color: var(--text);
    width: 15em;
    max-width: 100%;
    box-sizing: border-box;
  }
  select {
    font: inherit;
    font-size: 0.85rem;
    padding: 6px 10px;
    border-radius: 8px;
    border: 1px solid var(--border);
    background: var(--block);
    color: var(--text);
    max-width: 100%;
  }
  .pair select {
    font-size: 1rem;
    padding: 10px 12px;
  }
  input.code {
    width: 7.5em;
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    letter-spacing: 0.18em;
    text-transform: uppercase;
  }
  .pair input {
    width: 100%;
    font-size: 1rem;
    padding: 10px 12px;
  }
  .pair input.code {
    font-size: 1.6rem;
    text-align: center;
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
  .btn:hover:not(:disabled):not([aria-disabled='true']) {
    background: var(--block-hover);
  }
  .btn:disabled,
  .btn[aria-disabled='true'] {
    opacity: 0.5;
    cursor: default;
  }
  .sr {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip-path: inset(50%);
    white-space: nowrap;
  }
  .btn.pri {
    background: var(--accent);
    border-color: var(--accent);
    color: var(--on-accent);
    font-weight: 600;
  }
  .pair .btn.pri {
    padding: 10px 14px;
    font-size: 1rem;
  }
  .btn.danger {
    color: #ff8a80;
  }
  .msg {
    flex-basis: 100%;
    margin: 0;
    font-size: 0.8rem;
    color: var(--muted);
    min-height: 1em;
  }
  .row .msg {
    text-align: right;
  }
  .pair .msg {
    margin-top: 10px;
    font-size: 0.9rem;
  }
  .msg.bad {
    color: #ff8a80;
  }
  .link {
    display: inline-block;
    margin-top: 12px;
    color: var(--accent);
    font-size: 0.85rem;
  }
  ul {
    list-style: none;
    margin: 0;
    padding: 0;
  }
  li {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 8px 16px;
    padding: 8px 0;
    border-top: 1px solid var(--divider);
  }
  .dn {
    display: flex;
    flex-direction: column;
    gap: 2px;
    min-width: 0;
    flex: 1 1 200px;
  }
  .dn b {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .dn small.old,
  .dn small.unc {
    color: #ffb74d;
  }
  .ctl {
    display: flex;
    align-items: center;
    gap: 6px;
  }
  .ctl small.nost {
    max-width: 16em;
    text-align: right;
  }
  li.ask {
    border-left: 3px solid var(--accent);
    padding-left: 10px;
  }
  .appr {
    display: flex;
    flex-direction: column;
    gap: 6px;
    margin: 6px 0 2px;
    padding: 10px 12px;
    border-radius: 8px;
    background: var(--block);
    border: 1px solid var(--accent);
    max-width: 640px;
  }
  .appr b {
    white-space: normal;
  }
  .appr .btns {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
  }
  .appr .btn.pri {
    font-size: 0.95rem;
    padding: 8px 18px;
  }
  .act.top {
    padding: 0 0 8px;
  }
  .batch {
    margin: 8px 0 0;
    font-size: 0.85rem;
    font-weight: 600;
  }
  .batch.bad {
    color: #ff8a80;
  }
  .uh {
    flex: 1 1 200px;
  }
  .act {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: flex-end;
    gap: 6px 8px;
    padding-top: 8px;
  }
  .act .msg {
    flex-basis: auto;
  }
  /* light theme (Settings > Layout > Theme): html.light */
  :global(html.light) .btn.danger,
  :global(html.light) .msg.bad {
    color: #bf2727;
  }
  :global(html.light) .batch.bad {
    color: #bf2727;
  }
  :global(html.light) .dn small.old,
  :global(html.light) .dn small.unc {
    color: #935400;
  }

</style>
