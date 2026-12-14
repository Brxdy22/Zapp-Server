<script>
  // dev140 Settings > Sports (lazy chunk, strings 'sports'; never for kid profiles): follow teams for the
  // in-app alerts (game started, close game late). The teams list (GET /api/sports/teams) loads only when the
  // panel is opened; a tick saves the profile pref sportsFollow at once (PUT /api/profiles/prefs). Empty = off.
  import { t, tp } from './i18n.svelte.js';
  import { P as PR } from './profiles.svelte.js';
  import { putPref } from './prefput.js';
  import { TEAMS_URL, teamGroups, toggleFollow, cleanFollow, FOLLOW_MAX } from './sports-core.js';

  let groups = $state.raw(null); // null = not loaded
  let err = $state(false);
  let off = $state(false); // server has no TEAMARR_URL: no teams list (1.0-rc1)
  let asked = false;
  const follow = $derived(cleanFollow(PR.prefs?.sportsFollow));
  const on = $derived(new Set(follow));

  function loadTeams() {
    if (asked) return;
    asked = true;
    fetch(TEAMS_URL)
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .then((d) => ((off = d?.off === true), (groups = teamGroups(d?.teams))))
      .catch(() => ((err = true), (groups = []), (asked = false)));
  }
  async function set(k, v) {
    if (v && !on.has(k) && follow.length >= FOLLOW_MAX) return;
    err = !(await putPref('sportsFollow', toggleFollow(follow, k, v)));
  }
  // followed keys not in today's teams list (no channel now): still shown, so they can be unticked
  const extra = $derived(groups ? follow.filter((k) => !groups.some((g) => g.teams.some((x) => x.k === k))) : []);
</script>

<section aria-labelledby="sp-h">
  <h2 id="sp-h">{t('sports.title')}</h2>
  <details ontoggle={(e) => e.currentTarget.open && loadTeams()}>
    <summary>
      <b>{t('sports.follow')}</b>
      <small>{follow.length ? tp('sports.following', follow.length, { n: follow.length }) : t('sports.off')}</small>
    </summary>
    <div class="row">
      <small>{t('sports.hint')}</small>
      {#if groups === null}
        <small>{t('common.loading')}</small>
      {:else if !groups.length && !extra.length}
        <small>{t(off ? 'sports.offHint' : 'sports.noTeams')}</small>
      {:else}
        {#each groups as g (g.lg)}
          <fieldset>
            <legend>{g.lg}</legend>
            {#each g.teams as x (x.k)}
              <label><input type="checkbox" checked={on.has(x.k)} onchange={(e) => set(x.k, e.currentTarget.checked)} />{x.n}</label>
            {/each}
          </fieldset>
        {/each}
        {#if extra.length}
          <fieldset>
            <legend>{t('sports.other')}</legend>
            {#each extra as k (k)}
              <label><input type="checkbox" checked onchange={(e) => set(k, e.currentTarget.checked)} />{k.split(':').slice(1).join(' ').toUpperCase()}</label>
            {/each}
          </fieldset>
        {/if}
      {/if}
      {#if err}<small class="bad" role="alert">{t('sports.err')}</small>{/if}
    </div>
  </details>
</section>

<style>
  section {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    padding: 4px 16px;
  }
  h2 {
    margin: 12px 0 4px;
    font-size: 0.8rem;
    letter-spacing: 0.06em;
    text-transform: uppercase;
    color: var(--muted);
  }
  summary {
    display: flex;
    align-items: baseline;
    justify-content: space-between;
    gap: 12px;
    padding: 8px 0 12px;
    cursor: pointer;
  }
  .row {
    display: flex;
    flex-direction: column;
    gap: 8px;
    padding: 0 0 12px;
  }
  fieldset {
    margin: 0;
    padding: 6px 0 2px;
    border: 0;
    border-top: 1px solid var(--border);
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(190px, 1fr));
    gap: 2px 12px;
  }
  legend {
    padding: 0 6px 0 0;
    font-size: 0.78rem;
    font-weight: 700;
    color: var(--muted);
  }
  label {
    display: flex;
    align-items: center;
    gap: 8px;
    min-width: 0;
    padding: 3px 0;
    cursor: pointer;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  small {
    color: var(--muted);
  }
  .bad {
    color: var(--danger, #e66);
  }
</style>
