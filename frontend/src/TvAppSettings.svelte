<script>
  // Settings > TV app (lazy chunk, 1.1-dev4): the TV APK this server offers to paired TVs. Shows the stored
  // version (+ the previous one), uploads a new APK (XHR for upload progress), removes all. One GET on open,
  // nothing polls. Admins, web only, never kids (Settings.svelte gates it; the server checks admin too).
  // Uploading or removing fires a 'zapp:tvapp' window event so the Devices card reloads its list once.
  import { t } from './i18n.svelte.js';
  import { okVersion, okCode, okApk, fmtSize, shortSha, uploadErr, MAX_APK } from './tvapp.js';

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

  const set = (j) => {
    cur = j?.current || null;
    prev = j?.previous || null;
  };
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
  :global(html.light) .msg.bad {
    color: #bf2727;
  }
</style>
