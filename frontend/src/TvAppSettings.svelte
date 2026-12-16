<script>
  // Settings > TV app (lazy chunk, 1.1-dev4): the TV APK this server offers to paired TVs. Shows the stored
  // version (+ the previous one), uploads a new APK (XHR for upload progress), removes all. One GET on open,
  // nothing polls. Admins, web only, never kids (Settings.svelte gates it; the server checks admin too).
  // Uploading or removing fires a 'zapp:tvapp' window event so the Devices card reloads its list once.
  // 1.1-dev5: "Get new versions from GitHub": mode (Settings tvAppAuto), repo (tvAppRepo), Check now
  // (POST /api/tvapp/check, one request, no polling) and the last check line; manual upload stays as fallback.
  import { t } from './i18n.svelte.js';
  // 1.1-dev7: Install approval (Settings tvAppApprove on/off): TVs 1.1.1+ wait for Approve install in Devices.
  import { okCode, okApk, fmtSize, shortSha, uploadErr, MAX_APK, AUTO_MODES, APPROVE_MODES, okRepo, lastKey } from './tvapp.js';
  // 1.1-dev10: labelled boxes, prefill from zapp-tv-<ver>.apk / .json, per-field errors, Swap hint (tvupload.js)
  import { normVer, normCode, verFromName, splitPick, readMeta, fieldErrs, swapped, short } from './tvupload.js';
  // 1.1-dev11: pane "App updates" of Settings > TVs and updates (no card / heading of its own) + scheduled update
  import TvSchedule from './TvSchedule.svelte';

  let cur = $state(undefined); // undefined while loading, null when none stored
  let prev = $state(null);
  let ver = $state('');
  let code = $state('');
  let file = $state(null);
  let pct = $state(-1); // upload progress, -1 = idle
  let msg = $state('');
  let bad = $state(false);
  let arm = $state(false); // Remove confirm
  let fileEl;
  let metaEl;
  let vnEl;
  let vcEl;
  let err = $state({ ver: '', code: '' }); // per-field i18n keys ('' = fine)
  let metaSeq = 0; // only the newest version file read may fill the boxes
  let apkVer = ''; // version from the picked APK's file name
  let xhr = null;
  let auto = $state(null); // {mode, repo, last, running} from GET /api/tvapp
  let repo = $state('');
  let checking = $state(false);
  let amsg = $state('');
  let abad = $state(false);
  let sched = $state(null); // 1.1-dev11 {schedule, next_run, last_run} from GET /api/tvapp (null: old server)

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

  const note = (k, p, b = false) => {
    msg = t(k, p); // "Filled from ..." / version file problems share the form's status line
    bad = b;
  };

  // APK picker (also takes the .json when both are picked together)
  function pickApk(e) {
    const { apk, meta } = splitPick(e.currentTarget.files);
    file = apk;
    apkVer = apk ? verFromName(apk.name) : '';
    msg = '';
    bad = false;
    if (meta) return loadMeta(meta);
    if (apkVer) {
      ver = apkVer;
      err.ver = '';
      note('tvapp.filledName', { f: short(apk.name) });
    }
  }

  // version file (zapp-tv-<ver>.json): read here only, never uploaded
  async function loadMeta(f) {
    const my = ++metaSeq;
    if (!f) return;
    const r = await readMeta(f);
    if (my !== metaSeq) return;
    if (!r.ok) return note(r.key, { f: short(f.name) }, true);
    ver = r.name;
    code = String(r.code);
    err = { ver: '', code: '' };
    if (apkVer && apkVer !== r.name) note('tvapp.mismatch', { a: r.name, b: apkVer }, true);
    else note('tvapp.filled', { f: short(f.name) });
  }

  function swap() {
    [ver, code] = [normVer(code), normCode(ver)];
    err = { ver: '', code: '' };
  }

  function upload(e) {
    e.preventDefault();
    if (pct >= 0) return;
    if (!okApk(file)) return fail(file && file.size > MAX_APK ? 'tvapp.errBig' : 'tvapp.errFile');
    ver = normVer(ver);
    code = normCode(code);
    err = fieldErrs(ver, code);
    if (err.ver || err.code) {
      msg = '';
      (err.ver ? vnEl : vcEl)?.focus();
      return;
    }
    const n = okCode(code);
    if (cur && n < cur.versionCode) return fail('tvapp.errOlder');
    const fd = new FormData();
    fd.append('versionName', ver);
    fd.append('versionCode', String(n));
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
        msg = t('tvapp.uploaded', { v: j?.current?.versionName || ver });
        ver = code = apkVer = '';
        file = null;
        metaSeq++;
        if (fileEl) fileEl.value = '';
        if (metaEl) metaEl.value = '';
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

  const lk = $derived(lastKey(auto?.last));
  const swp = $derived(swapped(ver, code));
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
        <input bind:this={fileEl} type="file" accept=".apk,application/vnd.android.package-archive,.json" multiple
          disabled={pct >= 0} onchange={pickApk} /></label>
      <label class="fld wide"><span>{t('tvapp.metaFile')}</span>
        <input bind:this={metaEl} type="file" accept=".json,application/json" disabled={pct >= 0} aria-describedby="tvapp-meta-hint"
          onchange={(e) => loadMeta(e.currentTarget.files?.[0])} /></label>
      <small id="tvapp-meta-hint" class="wide">{t('tvapp.metaHint')}</small>
      <label class="fld"><span>{t('tvapp.versionName')}</span>
        <input bind:this={vnEl} class="vn" placeholder={t('tvapp.verPh')} maxlength="19" autocomplete="off" spellcheck="false"
          bind:value={ver} disabled={pct >= 0} aria-invalid={!!err.ver} aria-describedby={err.ver ? 'tvapp-vn-err' : undefined}
          oninput={() => (err.ver = '')} /></label>
      <label class="fld"><span>{t('tvapp.versionCode')}</span>
        <input bind:this={vcEl} class="vc" inputmode="numeric" placeholder={t('tvapp.codePh')} maxlength="19" autocomplete="off"
          spellcheck="false" bind:value={code} disabled={pct >= 0} aria-invalid={!!err.code}
          aria-describedby={err.code ? 'tvapp-vc-err' : undefined} oninput={() => (err.code = '')} /></label>
      <button class="btn pri" type="submit" disabled={pct >= 0 || !file}>
        {pct >= 0 ? t('tvapp.uploading', { pct }) : t('tvapp.uploadBtn')}
      </button>
    </form>
    {#if err.ver}<small id="tvapp-vn-err" class="bad">{t(err.ver)}</small>{/if}
    {#if err.code}<small id="tvapp-vc-err" class="bad">{t(err.code)}</small>{/if}
    {#if swp && pct < 0}
      <div class="line"><small>{t('tvapp.swapHint')}</small><button class="btn" type="button" onclick={swap}>{t('tvapp.swap')}</button></div>
    {/if}
    {#if pct >= 0}<progress max="100" value={pct}></progress>{/if}
    <small>{t('tvapp.note')}</small>
    <p class="msg" class:bad role="status">{msg}</p>
  </div>
  {#if cur || prev}
    <div class="act">
      {#if arm}
        <span class="msg bad">{t('tvapp.confirmRemove')}</span>
        <button class="btn danger" onclick={remove}>{t('tvapp.yesRemove')}</button>
        <button class="btn" onclick={() => (arm = false)}>{t('common.cancel')}</button>
      {:else}
        <button class="btn danger" disabled={pct >= 0} onclick={() => (arm = true)}>{t('tvapp.remove')}</button>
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
  input.vn {
    width: 9em;
  }
  input.vc {
    width: 9em;
  }
  input[aria-invalid='true'] {
    border-color: #ff8a80;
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
  :global(html.light) input[aria-invalid='true'] {
    border-color: #bf2727;
  }
</style>
