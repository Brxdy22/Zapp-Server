<script>
  // Settings > Profiles > Kids and PIN (lazy chunk, admin only like the rest of Profiles). Household PIN
  // (optional: set / change / remove, D-pad directions; it only guards leaving a kid profile), Settings lock, and per profile: kid on / off, allowed live
  // groups, Movies & Series on / off. Requests only on a user action; the server enforces it all (kids.py).
  import { t } from './i18n.svelte.js';
  import { P, reload } from './profiles.svelte.js';
  import { D, loadData } from './data.svelte.js';
  import { answer } from './pin-core.js';

  loadData(); // the group list (once per page load, shared with the Live page)

  let pad = $state(null); // { title, confirm, check }
  let Pad = $state(null);
  let busy = $state(false);
  let msg = $state('');
  let bad = $state(false);
  let openPid = $state(null);

  const kids = $derived(P.list.filter((p) => p.id !== 1));
  // TV app (device token): the server refuses PIN / kid / lock writes from devices (kids.py _no_device, 403
  // 'device'), so the TV shows them read only and says where to change them (dev52: it showed "Wrong PIN")
  const ro = $derived(P.device);
  const groups = $derived.by(() => {
    const seen = new Set(D.groups.map((g) => g.id));
    const extra = Object.values(P.k.kids).flatMap((k) => k.groups).filter((id) => !seen.has(id));
    return [...D.groups, ...[...new Set(extra)].map((id) => ({ id, name: `#${id}` }))];
  });

  async function req(url, method, body) {
    busy = true;
    try {
      const r = await fetch(url, { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
      const d = await r.json().catch(() => ({}));
      const a = answer(r.status, d, r.headers.get('retry-after'));
      if (a.ok) {
        bad = false;
        await reload();
      } else if (!a.bad && !a.wait) {
        bad = true;
        msg = d.code === 'device' ? t('kid.tvOnly') : d.error || t('common.failedHttp', { status: r.status });
      }
      return a;
    } catch {
      bad = true;
      msg = t('common.unreachable');
      return { ok: false, net: true };
    } finally {
      busy = false;
    }
  }

  async function show(p) {
    if (!Pad) Pad = (await import('./PinPad.svelte')).default;
    pad = p;
  }
  const done = (text) => ((msg = text), (bad = false));

  function setPin() {
    show({ title: t('kid.newPin'), confirm: true, check: async (pin) => {
      const a = await req('/api/profiles/pin', 'PUT', { pin });
      if (a.ok) done(t('kid.pinSaved'));
      return a.ok || a.wait || a.bad ? a : { ok: true }; // other errors: shown below the section
    } });
  }
  function changePin() {
    show({ title: t('kid.oldPin'), check: async (old) => {
      // the old PIN is checked with the new one (one call); keep it only for the next pad
      setTimeout(() => show({ title: t('kid.newPin'), confirm: true, check: async (pin) => {
        const a = await req('/api/profiles/pin', 'PUT', { pin, old });
        if (a.ok) done(t('kid.pinSaved'));
        else if (a.bad) ((msg = t('kid.wrong')), (bad = true));
        return a.bad ? { ok: true } : a;
      } }), 0);
      return { ok: true };
    } });
  }
  function removePin() {
    show({ title: t('kid.oldPin'), check: async (old) => {
      const a = await req('/api/profiles/pin', 'DELETE', { old });
      if (a.ok) done(t('kid.pinRemoved'));
      return a.ok || a.wait || a.bad ? a : { ok: true };
    } });
  }
  async function slock(on) {
    const a = await req('/api/profiles/slock', 'PUT', { on });
    if (a.ok) done(on ? t('kid.slockOn') : t('kid.slockOff'));
  }
  const CAPS = [['mcap', ['G', 'PG', 'PG-13', 'R']], ['tcap', ['TV-Y', 'TV-Y7', 'TV-G', 'TV-PG', 'TV-14', 'TV-MA']]];
  async function kidSet(p, body) {
    const a = await req(`/api/profiles/kid/${p.id}`, 'PUT', body);
    if (a.ok) done(t('kid.saved', { name: p.name }));
  }
  function toggleGroup(p, id, on) {
    const g = new Set(P.k.kids[p.id]?.groups || []);
    if (on) g.add(id);
    else g.delete(id);
    kidSet(p, { kid: true, groups: [...g] });
  }
</script>

<div class="kids">
  <h3>{t('kid.title')}</h3>
  <small>{t('kid.hint')}</small>
  {#if ro}<p class="msg" role="note">{t('kid.tvOnly')}</p>{/if}
  <div class="act" data-pin-home>
    {#if ro}
      <span class="st">{P.k.pin ? t('kid.pinIsSet') : t('kid.noPin')}</span>
    {:else if P.k.pin}
      <span class="st">{t('kid.pinIsSet')}</span>
      <button class="btn" disabled={busy} onclick={changePin}>{t('kid.changePin')}</button>
      <button class="btn" disabled={busy} onclick={removePin}>{t('kid.removePin')}</button>
    {:else}
      <span class="st">{t('kid.noPin')}</span>
      <button class="btn pri" disabled={busy} onclick={setPin}>{t('kid.setPin')}</button>
    {/if}
  </div>
  <label class="chk">
    <input type="checkbox" checked={P.k.slock} disabled={ro || busy || !P.k.pin} onchange={(e) => slock(e.currentTarget.checked)} />
    <span>{t('kid.slock')}<small>{t('kid.slockHint')}</small></span>
  </label>
  {#each kids as p (p.id)}
    {@const k = P.k.kids[p.id]}
    <div class="kp">
      <label class="chk">
        <input type="checkbox" checked={!!k} disabled={ro || busy}
          onchange={(e) => kidSet(p, e.currentTarget.checked ? { kid: true, groups: [], mcap: null, tcap: null } : { kid: false })} />
        <span>{t('kid.isKid', { name: p.name })}</span>
      </label>
      {#if k}
        {#each CAPS as [key, opts] (key)}
          <label class="cap sub">
            <span>{t(`kid.${key}`)}</span>
            <select value={k[key] || ''} disabled={ro || busy}
              onchange={(e) => kidSet(p, { kid: true, [key]: e.currentTarget.value || null })}>
              <option value="">{t('kid.capNone')}</option>
              {#each opts as o (o)}<option value={o}>{o}</option>{/each}
            </select>
          </label>
        {/each}
        {#if k.mcap || k.tcap}<small class="sub">{t('kid.capHint')}</small>{/if}
        <button class="btn sub" onclick={() => (openPid = openPid === p.id ? null : p.id)} aria-expanded={openPid === p.id}>
          {t('kid.groups', { n: k.groups.length })}
        </button>
        {#if openPid === p.id}
          <div class="gl" role="group" aria-label={t('kid.groupsAria', { name: p.name })}>
            {#each groups as g (g.id)}
              <label class="chk"><input type="checkbox" checked={k.groups.includes(g.id)} disabled={ro || busy}
                onchange={(e) => toggleGroup(p, g.id, e.currentTarget.checked)} /><span>{g.name}</span></label>
            {/each}
          </div>
        {/if}
        {#if !k.groups.length}<small class="warn">{t('kid.noGroups')}</small>{/if}
      {/if}
    </div>
  {/each}
  {#if !P.k.pin}<small>{t('kid.pinOpt')}</small>{/if}
  {#if msg}<p class="msg" class:bad role="status">{msg}</p>{/if}
</div>

{#if pad && Pad}
  {#key pad}
    <Pad title={pad.title} confirm={pad.confirm} check={pad.check} onclose={() => (pad = null)} />
  {/key}
{/if}

<style>
  .kids {
    display: flex;
    flex-direction: column;
    gap: 8px;
    padding: 10px 0 4px;
    border-top: 1px solid var(--divider);
  }
  h3 {
    margin: 4px 0 0;
    font-size: 0.95rem;
  }
  small {
    color: var(--muted);
    font-size: 0.8rem;
  }
  .act {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px 8px;
  }
  .st {
    font-size: 0.85rem;
    margin-right: 4px;
  }
  .chk {
    display: flex;
    align-items: flex-start;
    gap: 8px;
    font-size: 0.9rem;
    cursor: pointer;
  }
  .chk span {
    display: flex;
    flex-direction: column;
    gap: 2px;
  }
  .kp {
    display: flex;
    flex-direction: column;
    gap: 6px;
    padding: 8px 0;
    border-top: 1px solid var(--divider);
  }
  .cap {
    display: flex;
    align-items: center;
    gap: 8px;
    font-size: 0.9rem;
  }
  .sub {
    margin-left: 26px;
    align-self: flex-start;
  }
  .gl {
    margin-left: 26px;
    max-height: 260px;
    overflow: auto;
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(min(200px, 100%), 1fr));
    gap: 4px 12px;
  }
  .warn {
    margin-left: 26px;
    color: #f5a623;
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
  .btn:disabled {
    opacity: 0.5;
    cursor: default;
  }
  .btn.pri {
    background: var(--accent);
    border-color: var(--accent);
    color: var(--on-accent);
  }
  .msg {
    margin: 0;
    font-size: 0.8rem;
    color: var(--muted);
  }
  .msg.bad {
    color: #ff8a80;
  }
  /* light theme: 4.5:1+ on the light surfaces (S6 contrast) */
  :global(html.light) .warn {
    color: #935400;
  }
  :global(html.light) .msg.bad {
    color: #bf2727;
  }
</style>
