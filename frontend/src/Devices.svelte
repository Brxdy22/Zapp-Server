<script>
  // TV pairing. Two uses, one lazy chunk:
  //  - Settings > Devices: approve a code by hand, list paired devices, revoke one / all.
  //  - #/pair?code=XXXXXX page (the TV's QR opens it): code prefilled, approve only (page = true).
  // Nothing runs until this chunk mounts; the device list is fetched once on mount (Settings only).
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
  let confirmAll = $state(false);
  let tick = 0;
  let nameEl;

  $effect(() => {
    if (!page) load();
    else if (code.length === 6) nameEl?.focus();
    return () => clearInterval(tick);
  });

  async function load() {
    try {
      const r = await fetch('/api/devices', { cache: 'no-store' });
      if (r.ok) list = (await r.json()).devices;
    } catch {}
  }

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
        body: JSON.stringify({ code, name: name.trim() || 'TV' }),
      });
      const d = await r.json().catch(() => ({}));
      if (r.ok) {
        bad = false;
        msg = `Paired "${d.device.name}". The TV signs in within a few seconds.`;
        code = name = '';
        if (!page) list = [d.device, ...(list || [])];
      } else {
        bad = true;
        if (r.status === 429) countdown(d.wait || 5);
        msg =
          r.status === 429 ? 'Too many wrong codes.' : r.status === 404 ? 'Code unknown or expired. Check the TV.' : d.error || `Failed (HTTP ${r.status})`;
      }
    } catch {
      bad = true;
      msg = 'Failed: server not reachable.';
    }
    busy = false;
  }

  async function revoke(id) {
    const r = await fetch(id == null ? '/api/devices' : `/api/devices/${id}`, { method: 'DELETE' }).catch(() => null);
    if (r && (r.ok || r.status === 404)) list = id == null ? [] : list.filter((x) => x.id !== id);
    confirmAll = false;
  }

  const fmt = (t) =>
    t ? new Date(t * 1000).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' }) : 'never';
</script>

{#snippet form()}
  <form onsubmit={approve}>
    <input class="code" aria-label="Pairing code" placeholder="CODE" autocomplete="off" autocapitalize="characters"
      spellcheck="false" maxlength="7" bind:value={code} oninput={() => (code = clean(code))} />
    <input bind:this={nameEl} aria-label="Device name" placeholder="Name (e.g. Living room TV)" maxlength="40" bind:value={name} />
    <button class="btn pri" type="submit" disabled={busy || wait > 0 || code.length !== 6}>
      {busy ? 'Pairing…' : 'Pair device'}
    </button>
  </form>
  <p class="msg" class:bad role="status">{msg}{wait > 0 ? ` Try again in ${wait} s.` : ''}</p>
{/snippet}

{#if page}
  <div class="pair">
    <section>
      <h1>Pair a TV</h1>
      <p class="hint">Check the code matches the one on the TV screen, give the TV a name, then pair.</p>
      {@render form()}
      <a class="link" href="#/settings">Manage devices in Settings</a>
    </section>
  </div>
{:else}
  <section>
    <h2>Devices</h2>
    <div class="row">
      <div class="lbl">
        <b>Pair a TV</b><small>Enter the 6-character code shown on the TV app, or scan its QR code with your phone.</small>
      </div>
      {@render form()}
    </div>
    <div class="row col">
      <div class="lbl"><b>Paired devices</b><small>Revoking signs the device out at once.</small></div>
      {#if list === null}
        <small>…</small>
      {:else if !list.length}
        <small>No devices paired.</small>
      {:else}
        <ul>
          {#each list as d (d.id)}
            <li>
              <div class="dn">
                <b>{d.name}</b><small>Added {fmt(d.created)} · Last seen {fmt(d.last_seen)}</small>
              </div>
              <button class="btn danger" onclick={() => revoke(d.id)}>Revoke</button>
            </li>
          {/each}
        </ul>
        <div class="act">
          {#if confirmAll}
            <span class="msg bad">Sign out every device?</span>
            <button class="btn danger" onclick={() => revoke(null)}>Yes, revoke all</button>
            <button class="btn" onclick={() => (confirmAll = false)}>Cancel</button>
          {:else}
            <button class="btn danger" onclick={() => (confirmAll = true)}>Revoke all</button>
          {/if}
        </div>
      {/if}
    </div>
  </section>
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
  h2 {
    margin: 12px 0 4px;
    font-size: 0.8rem;
    letter-spacing: 0.06em;
    text-transform: uppercase;
    color: var(--muted);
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
  }
  .dn b {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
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
  @media (prefers-color-scheme: light) {
    .btn.danger,
    .msg.bad {
      color: #c62828;
    }
  }
</style>
