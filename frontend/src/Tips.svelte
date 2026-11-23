<script>
  // dev73 onboarding tips strip (Dashboard Catalog tab): 3 cards, each dismissible, plus "Hide tips".
  // Own lazy chunk, imported only while a tip is left for this profile (Dashboard checks localStorage
  // first); no request of its own. Dismissed ids per profile: localStorage zapp.tips[.p<id>].
  import { t } from './i18n.svelte.js';
  import { sfx } from './profiles.svelte.js';
  import { tipsKey, tipsLeft, tipsStore } from './setup.js';

  let { ondone = () => {} } = $props();
  const read = () => {
    try {
      return tipsLeft(localStorage.getItem(tipsKey(sfx)));
    } catch {
      return [];
    }
  };
  let left = $state(read());
  const HREF = { live: '#/live', mine: '#/myzapp', settings: '#/settings' };

  const save = (ids) => {
    left = ids;
    try {
      localStorage.setItem(tipsKey(sfx), tipsStore(ids));
    } catch {}
    if (!ids.length) ondone();
  };
  const drop = (id) => save(left.filter((x) => x !== id));
</script>

{#if left.length}
  <section class="tips" aria-label={t('dash.tips.title')}>
    <div class="th">
      <h2>{t('dash.tips.title')}</h2>
      <button type="button" class="link" onclick={() => save([])}>{t('dash.tips.hideAll')}</button>
    </div>
    <div class="row" data-nav-row>
      {#each left as id (id)}
        <div class="card">
          <b>{t(`dash.tips.${id}.title`)}</b>
          <p>{t(`dash.tips.${id}.text`)}</p>
          <div class="acts">
            <a href={HREF[id]}>{t(`dash.tips.${id}.go`)}</a>
            <button type="button" class="link" onclick={() => drop(id)} aria-label={t('dash.tips.dismissOne', { name: t(`dash.tips.${id}.title`) })}
              >{t('dash.tips.dismiss')}</button
            >
          </div>
        </div>
      {/each}
    </div>
  </section>
{/if}

<style>
  .tips {
    margin: 4px 0 12px;
  }
  .th {
    display: flex;
    align-items: baseline;
    gap: 12px;
    margin: 0 2px 6px;
  }
  h2 {
    font-size: 15px;
    margin: 0;
  }
  .row {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
    gap: 10px;
  }
  .card {
    background: var(--surface);
    border-radius: var(--radius);
    padding: 12px 14px;
    display: flex;
    flex-direction: column;
    gap: 6px;
    min-width: 0;
  }
  p {
    margin: 0;
    color: var(--muted);
    font-size: 13px;
    line-height: 1.4;
  }
  .acts {
    display: flex;
    gap: 14px;
    align-items: center;
    margin-top: auto;
    padding-top: 4px;
  }
  .acts a {
    color: var(--accent);
    text-decoration: none;
    font-size: 13px;
  }
  .link {
    background: none;
    border: 0;
    padding: 0;
    color: var(--muted);
    font: inherit;
    font-size: 13px;
    cursor: pointer;
  }
  .link:hover,
  .acts a:hover {
    text-decoration: underline;
  }
  .link:focus-visible,
  .acts a:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 2px;
    border-radius: 4px;
  }
</style>
