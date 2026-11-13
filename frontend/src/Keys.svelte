<script>
  // "?" keyboard shortcut help (lazy chunk: App.svelte imports it on the first "?", nothing before).
  // Lists the real keys of Player.svelte (live), VodPlayer.svelte (movies / episodes) and Guide.svelte.
  // Esc, the close button or a click on the backdrop closes it; focus goes back where it was.
  import { onMount } from 'svelte';

  let { onclose } = $props();

  const GROUPS = [
    {
      title: 'Live TV player',
      keys: [
        [['Space', 'K'], 'Play / pause'],
        [['M'], 'Mute / unmute'],
        [['F'], 'Fullscreen'],
        [['↑', '↓'], 'Volume up / down 5%'],
        [['1', '2', '3', '4'], 'Pick a tile (multi view)'],
        [['Esc'], 'Close the mini player'],
      ],
    },
    {
      title: 'Movie / episode player',
      keys: [
        [['Space', 'K'], 'Play / pause'],
        [['←', 'J'], 'Skip back'],
        [['→', 'L'], 'Skip forward'],
        [['M'], 'Mute / unmute'],
        [['F'], 'Fullscreen'],
        [['Shift+N'], 'Next episode'],
        [['Esc'], 'Back to the mini player'],
      ],
      note: 'Mini player: Space / K and M only. Skip length is set in Settings.',
    },
    {
      title: 'Guide',
      keys: [
        [['/'], 'Search channels'],
        [['↓', 'Enter'], 'From search into the guide'],
        [['Esc'], 'Clear the search'],
        [['←', '→', '↑', '↓'], 'Move through programmes'],
        [['Enter'], 'Play the channel'],
      ],
    },
    { title: 'Anywhere', keys: [[['?'], 'Show this help'], [['Esc'], 'Close it']] },
  ];

  let dlg;
  onMount(() => {
    const back = document.activeElement;
    dlg?.focus();
    // capture + preventDefault: the players' own Esc (they skip prevented keys) never fires under the help
    const on = (e) => {
      if (e.key === 'Escape' || e.key === '?') {
        e.preventDefault();
        e.stopPropagation();
        onclose();
      } else if (e.key === 'Tab') {
        e.preventDefault(); // one control inside: keep focus in the dialog
        dlg?.querySelector('button')?.focus();
      }
    };
    addEventListener('keydown', on, true);
    return () => {
      removeEventListener('keydown', on, true);
      back?.focus?.({ preventScroll: true });
    };
  });
</script>

<!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions (Esc closes; backdrop click is a mouse extra) -->
<div class="back" onclick={(e) => e.target === e.currentTarget && onclose()}>
  <div class="dlg" role="dialog" aria-modal="true" aria-labelledby="keys-h" tabindex="-1" bind:this={dlg}>
    <header>
      <h2 id="keys-h">Keyboard shortcuts</h2>
      <button type="button" class="x" aria-label="Close" onclick={onclose}>×</button>
    </header>
    <div class="cols">
      {#each GROUPS as g (g.title)}
        <section>
          <h3>{g.title}</h3>
          <dl>
            {#each g.keys as [ks, what] (what + ks.join())}
              <dt>{#each ks as k (k)}<kbd>{k}</kbd>{/each}</dt>
              <dd>{what}</dd>
            {/each}
          </dl>
          {#if g.note}<p class="note">{g.note}</p>{/if}
        </section>
      {/each}
    </div>
    <p class="note">Keys do nothing while you type in a search box.</p>
  </div>
</div>

<style>
  .back {
    position: fixed;
    inset: 0;
    z-index: 1000;
    display: grid;
    place-items: center;
    padding: 16px;
    background: rgba(0, 0, 0, 0.55);
  }
  .dlg {
    width: min(760px, 100%);
    max-height: calc(100dvh - 32px);
    overflow: auto;
    box-sizing: border-box;
    padding: 18px 20px;
    border: 1px solid var(--border);
    border-radius: 12px;
    background: var(--panel);
    color: var(--text);
    box-shadow: 0 18px 50px rgba(0, 0, 0, 0.45);
  }
  .dlg:focus {
    outline: none;
  }
  header {
    display: flex;
    align-items: center;
    margin-bottom: 8px;
  }
  h2 {
    margin: 0;
    font-size: 18px;
  }
  .x {
    margin-left: auto;
    width: 32px;
    height: 32px;
    border: 0;
    border-radius: 8px;
    background: transparent;
    color: var(--text);
    font-size: 22px;
    line-height: 1;
    cursor: pointer;
  }
  .x:hover {
    background: var(--hover);
  }
  .cols {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(300px, 1fr));
    gap: 4px 28px;
  }
  h3 {
    margin: 12px 0 6px;
    font-size: 13px;
    text-transform: uppercase;
    letter-spacing: 0.06em;
    color: var(--muted);
  }
  dl {
    display: grid;
    grid-template-columns: auto 1fr;
    gap: 6px 14px;
    margin: 0;
    align-items: center;
  }
  dt {
    display: flex;
    flex-wrap: wrap;
    gap: 4px;
    align-items: center;
  }
  dd {
    margin: 0;
    font-size: 14px;
  }
  kbd {
    min-width: 1.6em;
    padding: 2px 7px;
    border: 1px solid var(--border);
    border-bottom-width: 2px;
    border-radius: 6px;
    background: var(--bg);
    font: 600 12px/1.4 ui-monospace, SFMono-Regular, Menlo, monospace;
    text-align: center;
    box-sizing: border-box;
  }
  .note {
    margin: 8px 0 0;
    font-size: 12px;
    color: var(--muted);
  }
</style>
