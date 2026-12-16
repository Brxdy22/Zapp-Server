<script>
  // Settings > TV app (lazy chunk, 1.1-dev4): the TV APK this server offers to paired TVs. Shows the stored
  // version (+ the previous one), uploads a new APK (XHR for upload progress), removes all. One GET on open,
  // nothing polls. Admins, web only, never kids (Settings.svelte gates it; the server checks admin too).
  // Uploading or removing fires a 'zapp:tvapp' window event so the Devices card reloads its list once.
  // 1.1-dev5: "Get new versions from GitHub": mode (Settings tvAppAuto), repo (tvAppRepo), Check now
  // (POST /api/tvapp/check, one request, no polling) and the last check line; manual upload stays as fallback.
  import { t } from './i18n.svelte.js';
  // 1.1-dev7: Install approval (Settings tvAppApprove on/off): TVs 1.1.1+ wait for Approve install in Devices.
  import { okApk, fmtSize, shortSha, uploadErr, MAX_APK, AUTO_MODES, APPROVE_MODES, okRepo, lastKey } from './tvapp.js';
  // 1.1-dev13: the upload form is just the APK picker (the server reads versionName / versionCode from the APK
  // manifest), plus a GitHub releases picker: list loaded on first open (GET /api/tvapp/releases), Fetch selected
  // (POST /api/tvapp/fetch). No request on page load, nothing polls (tvreleases.js).
  import { relOpts, relLabel, whyText, pickFirst, markStored, relErr, storedKey } from './tvreleases.js';
  // 1.1-dev11: pane "App updates" of Settings > TVs and updates (no card / heading of its own) + scheduled update
  import TvSchedule from './TvSchedule.svelte';

  let cur = $state(undefined); // undefined while loading, null when none stored
  let prev = $state(null);
  let file = $state(null);
  let pct = $state(-1); // upload progress, -1 = idle
  let msg = $state('');
  let bad = $state(false);
  let arm = $state(false); // Remove confirm
  let fileEl;
  let xhr = null;
  let auto = $state(null); // {mode, repo, last, running} from GET /api/tvapp
  let repo = $state('');
  let checking = $state(false);
  let amsg = $state('');
  let abad = $state(false);
  let sched = $state(null); // 1.1-dev11 {schedule, next_run, last_run} from GET /api/tvapp (null: old server)
  let rel = $state(null); // 1.1-dev13 GET /api/tvapp/releases answer {repo, at, cached, throttled, items}; null = not loaded
  let relBusy = $state(''); // '' | 'list' | 'fetch'
  let relSel = $state('');
  let rmsg = $state('');
  let rbad = $state(false);

  const set = (j) => {
    cur = j?.current || null;
    prev = j?.previous || null;
    if (j?.auto) {
      auto = j.auto;
      repo = j.auto.repo || '';
    }
    if (j && 'schedule' in j) sched = { schedule: j.schedule, next_run: j.next_run ?? null, last_run: j.last_run ?? null };
  };
  const afail = (k, p) => {
    abad = true;
    amsg = t(k, p);
  };

  async function put(body) {
    const r = await fetch('/api/settings', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    if (!r.ok) throw new Error(r.status === 403 ? t('tvapp.errAdmin') : `HTTP ${r.status}`);
  }

  async function setMode(m) {
    if (!auto || !AUTO_MODES.includes(m) || m === auto.mode) return;
    const was = auto.mode;
    auto.mode = m;
    try {
      await put({ tvAppAuto: m });
      abad = false;
      amsg = t('tvapp.auto.saved');
    } catch (e) {
      auto.mode = was;
      afail('common.failed', { error: e.message || e });
    }
  }

  async function setApprove(m) {
    if (!auto || !APPROVE_MODES.includes(m) || m === auto.approve) return;
    const was = auto.approve;
    auto.approve = m;
    try {
      await put({ tvAppApprove: m });
      abad = false;
      amsg = t('tvapp.auto.saved');
      changed(); // Devices card shows / hides Approve install
    } catch (e) {
      auto.approve = was;
      afail('common.failed', { error: e.message || e });
    }
  }

  async function saveRepo(e) {
    e.preventDefault();
    const v = repo.trim();
    if (!okRepo(v)) return afail('tvapp.auto.errRepo');
    try {
      await put({ tvAppRepo: v });
      auto.repo = v;
      abad = false;
      amsg = t('tvapp.auto.saved');
    } catch (err) {
      afail('common.failed', { error: err.message || err });
    }
  }

  async function checkNow() {
    if (checking) return;
    checking = true;
    amsg = '';
    try {
      const r = await fetch('/api/tvapp/check', { method: 'POST' });
      const j = await r.json().catch(() => ({}));
      if (r.status === 409) return afail('tvapp.auto.busy');
      if (!r.ok) return afail(...uploadErr(r.status, j));
      const had = cur?.versionCode;
      set(j);
      abad = !j.result?.ok;
      if (j.result?.stored && cur?.versionCode !== had) changed();
    } catch {
      afail('common.unreachable');
    } finally {
      checking = false;
    }
  }
  const changed = () => window.dispatchEvent(new Event('zapp:tvapp'));

  async function load() {
    try {
      const r = await fetch('/api/tvapp', { cache: 'no-store' });
      const j = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(j.error || `HTTP ${r.status}`);
      set(j);
      return j;
    } catch (e) {
      if (cur !== undefined) throw e; // a reload (schedule save): the caller reports it
      cur = null;
      bad = true;
      msg = t('common.failed', { error: e.message || e });
    }
  }

  load();
  $effect(() => () => xhr?.abort()); // leaving Settings mid-upload: stop it

  const fail = (k, p) => {
    bad = true;
    msg = t(k, p);
  };

  function pickApk(e) {
    file = e.currentTarget.files?.[0] || null;
    msg = '';
    bad = false;
  }

  function upload(e) {
    e.preventDefault();
    if (pct >= 0 || relBusy === 'fetch') return;
    if (!okApk(file)) return fail(file && file.size > MAX_APK ? 'tvapp.errBig' : 'tvapp.errFile');
    const fd = new FormData(); // only the APK: the server reads the version from its manifest
    fd.append('file', file);
    msg = '';
    bad = false;
    pct = 0;
    const x = (xhr = new XMLHttpRequest());
    x.open('POST', '/api/tvapp');
    x.upload.onprogress = (ev) => ev.lengthComputable && (pct = Math.min(99, Math.floor((ev.loaded / ev.total) * 100)));
    x.onload = () => {
      xhr = null;
      pct = -1;
      let j = null;
      try {
        j = JSON.parse(x.responseText);
      } catch {}
      if (x.status === 200) {
        set(j);
        const k = storedKey(j);
        msg = k ? t(k[0], k[1]) : '';
        file = null;
        if (fileEl) fileEl.value = '';
        if (rel) rel.items = markStored(rel.items, '', cur?.versionName);
        changed();
      } else fail(...uploadErr(x.status, j));
    };
    x.onerror = x.onabort = () => {
      xhr = null;
      pct = -1;
      fail('common.unreachable');
    };
    x.send(fd);
  }

  async function remove() {
    arm = false;
    try {
      const r = await fetch('/api/tvapp', { method: 'DELETE' });
      const j = await r.json().catch(() => ({}));
      if (!r.ok) return fail(...uploadErr(r.status, j));
      set(j);
      bad = false;
      msg = t('tvapp.removed');
      changed();
    } catch {
      fail('common.unreachable');
    }
  }

  // GitHub releases picker: first focus / press of the select (or Load) loads the list once; Refresh asks GitHub again
  async function loadRel(refresh = false) {
    if (relBusy || (rel && !refresh)) return;
    relBusy = 'list';
    rmsg = '';
    try {
      const r = await fetch(`/api/tvapp/releases${refresh ? '?refresh=1' : ''}`, { cache: 'no-store' });
      const j = await r.json().catch(() => ({}));
      if (!r.ok) {
        rbad = true;
        rmsg = t(...relErr(r.status, j));
        return;
      }
      rel = { ...j, items: Array.isArray(j.items) ? j.items : [] };
      rbad = false;
      if (j.throttled) rmsg = t('tvapp.gh.throttled');
      if (!opts.some((o) => o.value === relSel && !o.disabled)) relSel = pickFirst(opts);
    } catch {
      rbad = true;
      rmsg = t('common.unreachable');
    } finally {
      relBusy = '';
    }
  }

  async function fetchRel() {
    const tag = relSel;
    if (!tag || relBusy || pct >= 0 || !opts.find((o) => o.value === tag && !o.disabled)) return;
    relBusy = 'fetch';
    rmsg = '';
    try {
      const r = await fetch('/api/tvapp/fetch', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ tag }) });
      const j = await r.json().catch(() => ({}));
      if (!r.ok) {
        rbad = true;
        rmsg = t(...relErr(r.status, j));
        return;
      }
      set(j);
      rel.items = markStored(rel.items, tag);
      relSel = pickFirst(opts);
      const k = storedKey(j);
      rbad = false;
      rmsg = k ? t(k[0], k[1]) : '';
      changed();
    } catch {
      rbad = true;
      rmsg = t('common.unreachable');
    } finally {
      relBusy = '';
    }
  }

  const opts = $derived(relOpts(rel?.items, cur?.versionName));
  const anyOlder = $derived(opts.some((o) => o.marks.includes('older')));
  const lk = $derived(lastKey(auto?.last));
  const when = (s) => (s ? new Date(s * 1000).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' }) : '');
</script>

{#snippet info(a)}
  <span class="v">{a.versionName} <small>({a.versionCode})</small></span>
  <small>{t('tvapp.info', { size: fmtSize(a.size), sha: shortSha(a.sha256), date: when(a.uploaded) })}</small>
{/snippet}

<div class="emb">
  <div class="row col">
    <small>{t('tvapp.hint')}</small>
    {#if cur === undefined}
      <small>{t('common.loading')}</small>
    {:else if cur}
      <div class="cur"><b>{t('tvapp.stored')}</b>{@render info(cur)}</div>
      {#if prev}<div class="cur old"><b>{t('tvapp.previous')}</b>{@render info(prev)}</div>{/if}
    {:else}
      <small>{t('tvapp.none')}</small>
    {/if}
  </div>
  {#if auto}
    <div class="row col">
      <b>{t('tvapp.approve.title')}</b>
      <div class="line">
        <label for="tvapp-approve">{t('tvapp.approve.label')}</label>
        <select id="tvapp-approve" value={auto.approve || 'on'} onchange={(e) => setApprove(e.currentTarget.value)}>
          {#each APPROVE_MODES as m (m)}<option value={m}>{t(`tvapp.approve.${m}`)}</option>{/each}
        </select>
      </div>
      <small>{(auto.approve || 'on') === 'off' ? t('tvapp.approve.offHint') : t('tvapp.approve.onHint')}</small>
      <small>{t('tvapp.approve.hint')}</small>
    </div>
    <div class="row col">
      <b>{t('tvapp.auto.title')}</b>
      <div class="line">
        <label for="tvapp-mode">{t('tvapp.auto.mode')}</label>
        <select id="tvapp-mode" value={auto.mode} onchange={(e) => setMode(e.currentTarget.value)}>
          {#each AUTO_MODES as m (m)}<option value={m}>{t(`tvapp.auto.${m}`)}</option>{/each}
        </select>
        <button class="btn" onclick={checkNow} disabled={checking || pct >= 0}>
          {checking ? t('tvapp.auto.checking') : t('tvapp.auto.check')}
        </button>
      </div>
      <small>{t('tvapp.auto.hint')}</small>
      <small class:bad={auto.last && !auto.last.ok}>
        {#if lk}{t('tvapp.auto.last', { date: when(auto.last.at) })} {t(lk[0], lk[1])}{:else}{t('tvapp.auto.never')}{/if}
      </small>
      <details>
        <summary>{t('tvapp.auto.repo')}</summary>
        <form onsubmit={saveRepo}>
          <input class="repo" aria-label={t('tvapp.auto.repo')} maxlength="140" autocomplete="off" spellcheck="false" bind:value={repo} />
          <button class="btn" type="submit">{t('tvapp.auto.save')}</button>
        </form>
        <small>{t('tvapp.auto.repoHint')}</small>
      </details>
      <p class="msg" class:bad={abad} role="status">{amsg}</p>
    </div>
  {/if}
  {#if sched}<TvSchedule data={sched} reload={load} />{/if}
  <div class="row col">
    <b>{t('tvapp.upload')}</b>
    <form onsubmit={upload} novalidate>
      <label class="fld wide"><span>{t('tvapp.file')}</span>
        <input bind:this={fileEl} type="file" accept=".apk,application/vnd.android.package-archive"
          disabled={pct >= 0 || relBusy === 'fetch'} aria-describedby="tvapp-file-hint" onchange={pickApk} /></label>
      <small id="tvapp-file-hint" class="wide">{t('tvapp.fileHint')}</small>
      <button class="btn pri" type="submit" disabled={pct >= 0 || !file || relBusy === 'fetch'}>
        {pct >= 0 ? t('tvapp.uploading', { pct }) : t('tvapp.uploadBtn')}
      </button>
    </form>
    {#if pct >= 0}<progress max="100" value={pct}></progress>{/if}
    <small>{t('tvapp.note')}</small>
    <p class="msg" class:bad role="status">{msg}</p>
  </div>
  <div class="row col">
    <div class="line">
      <label for="tvapp-rel"><b>{t('tvapp.gh.title')}</b></label>
      <select id="tvapp-rel" class="rel" bind:value={relSel} disabled={relBusy === 'fetch'} aria-describedby="tvapp-rel-hint"
        onfocus={() => loadRel()} onpointerdown={() => loadRel()}>
        {#if !rel}
          <option value="">{relBusy === 'list' ? t('tvapp.gh.loading') : t('tvapp.gh.openToLoad')}</option>
        {:else if !opts.length}
          <option value="">{t('tvapp.gh.empty')}</option>
        {:else}
          <option value="" disabled>{t('tvapp.gh.pick')}</option>
          {#each opts as o (o.value)}
            <option value={o.value} disabled={o.disabled} title={whyText(o, t) || undefined}>{relLabel(o, t)}</option>
          {/each}
        {/if}
      </select>
    </div>
    <div class="line">
      <button class="btn" type="button" disabled={!!relBusy} onclick={() => loadRel(!!rel)}>
        {relBusy === 'list' ? t('tvapp.gh.loading') : rel ? t('tvapp.gh.refresh') : t('tvapp.gh.load')}
      </button>
      <button class="btn pri" type="button" disabled={!!relBusy || pct >= 0 || !relSel} onclick={fetchRel}
        aria-label={relSel ? t('tvapp.gh.fetchAria', { tag: relSel }) : undefined}>
        {relBusy === 'fetch' ? t('tvapp.gh.fetching') : t('tvapp.gh.fetch')}
      </button>
    </div>
    {#if relBusy === 'fetch'}<progress aria-label={t('tvapp.gh.fetching')}></progress>{/if}
    <small id="tvapp-rel-hint">{t('tvapp.gh.hint')}</small>
    {#if anyOlder}<small>{t('tvapp.gh.mark.older')}: {t('tvapp.gh.whyOlder')}</small>{/if}
    {#if rel?.at}<small>{t('tvapp.gh.listed', { n: rel.items.length, repo: String(rel.repo || ''), date: when(rel.at) })}</small>{/if}
    <p class="msg" class:bad={rbad} role="status">{rmsg}</p>
  </div>
  {#if cur || prev}
    <div class="act">
      {#if arm}
        <span class="msg bad">{t('tvapp.confirmRemove')}</span>
        <button class="btn danger" onclick={remove}>{t('tvapp.yesRemove')}</button>
        <button class="btn" onclick={() => (arm = false)}>{t('common.cancel')}</button>
      {:else}
        <button class="btn danger" disabled={pct >= 0 || relBusy === 'fetch'} onclick={() => (arm = true)}>{t('tvapp.remove')}</button>
      {/if}
    </div>
  {/if}
</div>

<style>
  /* 1.1-dev11: a pane of Settings > TVs and updates (TvsSection.svelte draws the card and the tab heading) */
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
  .cur {
    display: flex;
    flex-wrap: wrap;
    align-items: baseline;
    gap: 4px 10px;
  }
  .cur.old {
    opacity: 0.75;
  }
  .v {
    font-variant-numeric: tabular-nums;
  }
  form {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px;
    max-width: 100%;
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
  input[type='file'] {
    width: 100%;
  }
  .fld {
    display: flex;
    flex-direction: column;
    gap: 3px;
    font-size: 0.8rem;
    color: var(--muted);
  }
  .wide {
    width: 100%;
  }
  form .btn.pri {
    align-self: flex-end;
  }
  .line {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px;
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
  input.repo {
    width: 22em;
  }
  select.rel {
    width: 24em;
  }
  details summary {
    cursor: pointer;
    font-size: 0.85rem;
    color: var(--muted);
    margin-bottom: 6px;
  }
  small.bad {
    color: #ff8a80;
  }
  progress {
    width: 100%;
    height: 6px;
    accent-color: var(--accent);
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
  .btn.danger {
    color: #ff8a80;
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
  .act {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: flex-end;
    gap: 6px 8px;
    padding: 0 0 12px;
  }
  :global(html.light) .btn.danger,
  :global(html.light) .msg.bad,
  :global(html.light) small.bad {
    color: #bf2727;
  }
</style>
