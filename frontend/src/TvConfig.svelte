<script>
  // 1.1.4-dev1 Settings > TVs and updates > TVs: server-pushed TV config (lazy chunk, admins, web only; Devices.svelte
  // mounts it under the TV list with the data its one GET /api/devices already has: no request of its own until a
  // change). One all-TVs default (PUT /api/devices/config) plus a per-TV override (PUT /api/devices/<id> {config}),
  // where "Default" follows the all-TVs value. TVs read it from GET /api/device/me (tvcfg.js). No timers.
  import { t, tp } from './i18n.svelte.js';
  import { FIELDS, cfgOf } from './tvcfg.js';

  let { devs = [], cfg = null } = $props();
  let def = $state(cfgOf(cfg?.default));
  // per-TV overrides (partial): the list's copy (d.tvcfg) until this pane saves a newer one
  let mine = $state({});
  const ovOf = (d) => mine[d.id] ?? d.tvcfg ?? {};
  let open = $state(null); // id of the TV whose override is open
  let busy = $state(false);
  let msg = $state('');
  let bad = $state(false);
  const KEYS = Object.keys(FIELDS);
  const val = (k, v) => t(`devices.cfg.v.${k}.${String(v)}`);

  async function put(url, body) {
    busy = true;
    msg = '';
    try {
      const r = await fetch(url, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      bad = false;
      msg = t('devices.cfg.saved');
      return await r.json();
    } catch (e) {
      bad = true;
      msg = t('common.failed', { error: e.message || e });
      return null;
    } finally {
      busy = false;
    }
  }
  async function setDef(k, v) {
    const j = await put('/api/devices/config', { ...def, [k]: v });
    if (j) def = cfgOf(j.default);
  }
  async function setTv(d, k, raw) {
    const id = d.id;
    const o = { ...ovOf(d) };
    if (raw === '') delete o[k];
    else o[k] = FIELDS[k].find((x) => String(x) === raw);
    const j = await put(`/api/devices/${id}`, { config: Object.keys(o).length ? o : null });
    if (j) mine[id] = j.device?.tvcfg || {};
  }
  const pick = (k, raw) => FIELDS[k].find((x) => String(x) === raw);
</script>

<div class="cfg">
  <div class="lbl"><b>{t('devices.cfg.title')}</b><small>{t('devices.cfg.hint')}</small></div>
  <div class="grid" role="group" aria-label={t('devices.cfg.allTvs')}>
    <b class="cap">{t('devices.cfg.allTvs')}</b>
    {#each KEYS as k (k)}
      <label>
        <span>{t(`devices.cfg.k.${k}`)}</span>
        <select disabled={busy} value={String(def[k])} onchange={(e) => setDef(k, pick(k, e.currentTarget.value))}>
          {#each FIELDS[k] as v (String(v))}<option value={String(v)}>{val(k, v)}</option>{/each}
        </select>
      </label>
    {/each}
  </div>
  <small class="note">{t('devices.cfg.note')}</small>
  {#if devs.length}
    <ul>
      {#each devs as d (d.id)}
        {@const o = ovOf(d)}
        {@const n = Object.keys(o).length}
        <li>
          <button class="btn" type="button" aria-expanded={open === d.id} onclick={() => (open = open === d.id ? null : d.id)}>
            {d.name}: {n ? tp('devices.cfg.own', n) : t('devices.cfg.followsDefault')}
          </button>
          {#if open === d.id}
            <div class="grid" role="group" aria-label={t('devices.cfg.forTv', { name: d.name })}>
              {#each KEYS as k (k)}
                <label>
                  <span>{t(`devices.cfg.k.${k}`)}</span>
                  <select disabled={busy} value={k in o ? String(o[k]) : ''} onchange={(e) => setTv(d, k, e.currentTarget.value)}>
                    <option value="">{t('devices.cfg.useDefault', { v: val(k, def[k]) })}</option>
                    {#each FIELDS[k] as v (String(v))}<option value={String(v)}>{val(k, v)}</option>{/each}
                  </select>
                </label>
              {/each}
            </div>
          {/if}
        </li>
      {/each}
    </ul>
  {/if}
  {#if msg}<p class="msg" class:bad role="status">{msg}</p>{/if}
</div>

<style>
  .cfg {
    display: flex;
    flex-direction: column;
    gap: 8px;
    padding: 10px 0;
    border-top: 1px solid var(--border);
  }
  .lbl {
    display: flex;
    flex-direction: column;
  }
  .lbl small,
  .note {
    color: var(--muted);
  }
  .grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(180px, 1fr));
    gap: 8px 12px;
    align-items: end;
  }
  .cap {
    grid-column: 1 / -1;
  }
  label {
    display: flex;
    flex-direction: column;
    gap: 2px;
    font-size: 0.9em;
  }
  ul {
    list-style: none;
    margin: 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    gap: 6px;
  }
  .msg.bad {
    color: var(--danger, #e5484d);
  }
</style>
