<script>
  // Settings > TV app (lazy chunk, 1.1-dev4): the TV APK this server offers to paired TVs. Shows the stored
  // version (+ the previous one), uploads a new APK (XHR for upload progress), removes all. One GET on open,
  // nothing polls. Admins, web only, never kids (Settings.svelte gates it; the server checks admin too).
  // Uploading or removing fires a 'zapp:tvapp' window event so the Devices card reloads its list once.
  // 1.1-dev5: "Get new versions from GitHub": mode (Settings tvAppAuto), repo (tvAppRepo), Check now
  // (POST /api/tvapp/check, one request, no polling) and the last check line; manual upload stays as fallback.
  import { t } from './i18n.svelte.js';
  // 1.1-dev7: Install approval (Settings tvAppApprove on/off): TVs 1.1.1+ wait for Approve install in Devices.
  import { okVersion, okCode, okApk, fmtSize, shortSha, uploadErr, MAX_APK, AUTO_MODES, APPROVE_MODES, okRepo, lastKey } from './tvapp.js';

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
  let xhr = null;
  let auto = $state(null); // {mode, repo, last, running} from GET /api/tvapp
  let repo = $state('');
  let checking = $state(false);
  let amsg = $state('');
  let abad = $state(false);

  const set = (j) => {
    cur = j?.current || null;
    prev = j?.previous || null;
    if (j?.auto) {
      auto = j.auto;
      repo = j.auto.repo || '';
    }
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
    } catch (e) {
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

  function upload(e) {
    e.preventDefault();
    if (pct >= 0) return;
    const n = okCode(code);
    if (!okApk(file)) return fail(file && file.size > MAX_APK ? 'tvapp.errBig' : 'tvapp.errFile');
    if (!okVersion(ver)) return fail('tvapp.errVer');
    if (n == null) return fail('tvapp.errCode');
    if (cur && n < cur.versionCode) return fail('tvapp.errOlder');
    const fd = new FormData();
    fd.append('versionName', ver.trim());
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
        msg = t('tvapp.uploaded', { v: j?.current?.versionName || ver.trim() });
        ver = code = '';
        file = null;
        if (fileEl) fileEl.value = '';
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
  const when = (s) => (s ? new Date(s * 1000).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' }) : '');
</script>

{#snippet info(a)}
  <span class="v">{a.versionName} <small>({a.versionCode})</small></span>
  <small>{t('tvapp.info', { size: fmtSize(a.size), sha: shortSha(a.sha256), date: when(a.uploaded) })}</small>
{/snippet}

<section aria-labelledby="tvapp-h">
  <h2 id="tvapp-h">{t('tvapp.title')}</h2>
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
  <div class="row col">
    <b>{t('tvapp.upload')}</b>
    <form onsubmit={upload}>
      <input bind:this={fileEl} type="file" accept=".apk,application/vnd.android.package-archive" aria-label={t('tvapp.file')}
        disabled={pct >= 0} onchange={(e) => (file = e.currentTarget.files?.[0] || null)} />
      <input class="vn" aria-label={t('tvapp.versionName')} placeholder={t('tvapp.versionName')} maxlength="19" autocomplete="off"
        spellcheck="false" bind:value={ver} disabled={pct >= 0} />
      <input class="vc" type="number" min="1" step="1" inputmode="numeric" aria-label={t('tvapp.versionCode')}
        placeholder={t('tvapp.versionCode')} bind:value={code} disabled={pct >= 0} />
      <button class="btn pri" type="submit" disabled={pct >= 0 || !file}>
        {pct >= 0 ? t('tvapp.uploading', { pct }) : t('tvapp.uploadBtn')}
      </button>
    </form>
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
</section>

<style>
  /* same look as Devices.svelte / Settings.svelte (scoped styles) */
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
</style>
