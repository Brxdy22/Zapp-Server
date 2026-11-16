<script>
  // Box grid for a Layout (boxes.svelte.js): Add box picker, boxes in order with a draggable title bar,
  // remove ×, corner resize grip and "auto" size reset. Box bodies come from the parent: body(id) snippet,
  // optional head(id) snippet for extras in the title bar (after the title). Box flags: small (lower
  // default size), sub (muted note after the title), flush (no body padding: full-bleed content),
  // plain (locked layout: no box frame, the title becomes a bold row heading; edit mode keeps the frame),
  // nohead (locked layout: no title bar at all, the content brings its own).
  // link(id): optional href of the box's full list; when locked the title becomes that link with a chevron.
  import { t } from './i18n.svelte.js';
  let { L, body, head = null, link = null, empty = null } = $props(); // empty default: t('catalog.grid.empty')
</script>

{#if L.picker && !L.locked}
  <div class="picker">
    {#if L.hidden.length}
      <ul>
        {#each L.hidden as id (id)}
          <li>
            <button type="button" onclick={() => L.addBox(id)}>
              <b>+ {L.boxes[id].title}</b><span>{L.boxes[id].desc}</span>
            </button>
          </li>
        {/each}
      </ul>
    {:else}
      <p class="muted small">{t('catalog.grid.allShown')}</p>
    {/if}
  </div>
{/if}

<!-- data-nav-list / data-nav-skip: TV double-tap Back goes to the first box item, never a box header (tvnav.js) -->
<div class="grid" data-nav-list class:locked={L.locked}>
  {#each L.order as id (id)}
    {@const B = L.boxes[id]}
    {@const sz = L.sizes[id]}
    {@const to = L.locked && link ? link(id) : null}
    <!-- svelte-ignore a11y_no_static_element_interactions (mouse drag only; order also resettable) -->
    <section
      class:small={B.small}
      class:flush={B.flush}
      class:plain={B.plain}
      class:nohead={B.nohead}
      class:dragging={L.dragId === id}
      class:drop-before={L.dropId === id && !L.dropAfter}
      class:drop-after={L.dropId === id && L.dropAfter}
      class:row={L.dropRow}
      class:sized={!!sz?.h}
      draggable={!L.locked && L.armId === id}
      onpointerdown={(e) => L.arm(e, id)}
      onpointerup={() => (L.armId = null)}
      ondragstart={(e) => L.dragStart(e, id)}
      ondragover={(e) => L.dragOver(e, id)}
      ondrop={(e) => L.drop(e, id)}
      ondragend={() => L.dragEnd()}
      style:width={sz?.w ? `${sz.w}px` : null}
      style:flex={sz?.w ? '0 1 auto' : null}
      style:height={sz?.h ? `${sz.h}px` : null}
    >
      <div class="pbody">
        <h2 data-nav-skip>
          {#if to}
            <a class="ttl tlink" href={to}>{B.title}<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 5l7 7-7 7" /></svg></a>
          {:else}
            <span class="ttl">{B.title}</span>
          {/if}
          {#if B.sub}<small class="bsub">{B.sub}</small>{/if}
          {#if head}{@render head(id)}{/if}
          {#if !L.locked}<button class="x" type="button" title={t('catalog.grid.remove')} aria-label={t('catalog.grid.removeName', { name: B.title })} onclick={() => L.removeBox(id)}>×</button>{/if}
        </h2>
        {@render body(id)}
      </div>
      {#if !L.locked}
        <!-- svelte-ignore a11y_no_static_element_interactions (mouse/touch resize; Reset layout restores sizes) -->
        <div
          class="grip"
          title={sz ? t('catalog.grid.resize') : t('catalog.grid.resizeAuto')}
          onpointerdown={(e) => L.resizeStart(e, id)}
          ondblclick={() => L.resizeReset(id)}
        ></div>
        {#if sz}
          <button class="auto" type="button" title={t('catalog.grid.autoTip')} onclick={() => L.resizeReset(id)}>{t('catalog.grid.auto')}</button>
        {/if}
      {/if}
    </section>
  {:else}
    <p class="muted">{empty ?? t('catalog.grid.empty')}</p>
  {/each}
</div>

<style>
  .muted {
    color: var(--muted);
  }
  .small {
    font-size: 13px;
  }
  p {
    margin: 6px 0;
  }
  ul {
    list-style: none;
    margin: 0;
    padding: 0;
  }
  /* Flex-wrap instead of grid so a user-set width is honoured; default boxes share rows evenly. */
  .grid {
    display: flex;
    flex-wrap: wrap;
    gap: 16px;
    align-items: flex-start;
  }
  /* Auto size by default: height fits content (no inner scroll), also when locked. A manual size from the grip
     sets inline width/height; then .pbody scrolls if content overflows. align-items:flex-start on .grid keeps
     a tall box from stretching its row siblings. */
  section {
    flex: 1 1 100%;
    min-width: min(100%, 280px);
    max-width: 100%;
    min-height: 120px;
    box-sizing: border-box;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    position: relative;
    display: flex;
    flex-direction: column;
  }
  section.small {
    flex-basis: 100%;
  }
  .pbody {
    flex: 1 1 auto;
    min-height: 0;
    overflow: auto;
    padding: 16px 18px;
    border-radius: inherit;
    contain: content;
  }
  /* Keep wheel inside only a box the user sized (it really scrolls). On auto-size boxes, contain stopped
     page scroll whenever the body had any stray overflow (1px rounding, a wide child): contain blocks
     chaining on both axes, so the wheel over the box went nowhere. */
  section.sized .pbody {
    overscroll-behavior: contain;
  }
  section.flush {
    min-height: 0;
  }
  section.flush .pbody {
    padding: 0;
  }
  .grip {
    position: absolute;
    right: 1px;
    bottom: 1px;
    width: 16px;
    height: 16px;
    cursor: nwse-resize;
    touch-action: none;
    z-index: 2;
    border-bottom-right-radius: var(--radius);
    background: linear-gradient(
      135deg,
      transparent 0 45%,
      var(--muted) 45% 52%,
      transparent 52% 64%,
      var(--muted) 64% 71%,
      transparent 71%
    );
    opacity: 0.55;
  }
  .grip:hover {
    opacity: 1;
  }
  .auto {
    position: absolute;
    right: 18px;
    bottom: 2px;
    z-index: 2;
    padding: 0 4px;
    font-size: 10px;
    line-height: 14px;
    color: var(--muted);
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 4px;
    cursor: pointer;
    opacity: 0.6;
  }
  .auto:hover {
    opacity: 1;
    color: var(--text);
  }
  h2 {
    margin: 0 0 12px;
    font-size: 16px;
    display: flex;
    align-items: center;
    gap: 10px;
  }
  .pbody > h2:first-child {
    cursor: grab;
    user-select: none;
    position: sticky;
    top: -16px;
    margin-top: -16px;
    padding: 16px 0 8px;
    margin-bottom: 4px;
    background: var(--surface);
    z-index: 1;
  }
  /* flush boxes: the bar keeps its own padding, content below runs edge to edge */
  section.flush .pbody > h2:first-child {
    top: 0;
    margin: 0;
    padding: 8px 14px;
  }
  .pbody > h2:first-child::before {
    content: '⠿';
    color: var(--muted);
    font-size: 14px;
    margin-right: -4px;
    opacity: 0.6;
  }
  .pbody > h2:first-child:hover::before {
    opacity: 1;
  }
  .grid.locked .pbody > h2:first-child {
    cursor: auto;
    user-select: text;
  }
  .grid.locked .pbody > h2:first-child::before {
    content: none;
  }
  /* locked layout: a row box with nothing to show (empty genre etc., marked .shelf-void) hides */
  .grid.locked > section:has(> .pbody > :global(.shelf-void)) {
    display: none;
  }
  /* locked layout, plain boxes (Catalog rows): no frame on the page ground, Netflix-style row heading */
  .grid.locked > section.plain {
    background: transparent;
    border: 0;
    border-radius: 0;
    min-height: 0;
  }
  .grid.locked > section.plain > .pbody {
    padding: 0;
    border-radius: 0;
  }
  .grid.locked > section.plain > .pbody > h2:first-child {
    position: static;
    margin: 0 0 8px;
    padding: 0;
    background: none;
    font-size: clamp(16px, 1.5vw, 20px);
    font-weight: 700;
  }
  .grid.locked > section.nohead > .pbody > h2:first-child {
    display: none;
  }
  .ttl {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  /* title as link to the full list: "Title >" (Apple TV style), chevron nudges on hover / focus */
  .tlink {
    display: inline-flex;
    align-items: center;
    gap: 2px;
    color: inherit;
    text-decoration: none;
    border-radius: 4px;
  }
  .tlink svg {
    flex: none;
    width: 1em;
    height: 1em;
    fill: none;
    stroke: currentColor;
    stroke-width: 2.6;
    stroke-linecap: round;
    stroke-linejoin: round;
    opacity: 0.7;
    transition: transform 0.15s ease;
  }
  .tlink:hover,
  .tlink:focus-visible {
    color: var(--accent);
  }
  .tlink:hover svg,
  .tlink:focus-visible svg {
    opacity: 1;
    transform: translateX(3px);
  }
  .tlink:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 2px;
  }
  @media (prefers-reduced-motion: reduce) {
    .tlink svg {
      transition: none;
    }
  }
  .bsub {
    font-weight: 400;
    font-size: 12px;
    color: var(--muted);
    white-space: nowrap;
  }
  .x {
    margin-left: auto;
    flex: none;
    font: inherit;
    font-size: 16px;
    line-height: 1;
    width: 24px;
    height: 24px;
    padding: 0;
    border: 0;
    border-radius: 6px;
    background: transparent;
    color: var(--muted);
    cursor: pointer;
  }
  .x:hover,
  .x:focus-visible {
    background: var(--hover);
    color: var(--text);
  }
  section.dragging {
    opacity: 0.45;
  }
  section.drop-before::after,
  section.drop-after::after {
    content: '';
    position: absolute;
    left: 8px;
    right: 8px;
    height: 3px;
    border-radius: 2px;
    background: var(--accent);
    pointer-events: none;
  }
  section.drop-before::after {
    top: -10px;
  }
  section.drop-after::after {
    bottom: -10px;
  }
  section.row.drop-before::after,
  section.row.drop-after::after {
    top: 8px;
    bottom: 8px;
    left: auto;
    right: auto;
    width: 3px;
    height: auto;
  }
  section.row.drop-before::after {
    left: -10px;
  }
  section.row.drop-after::after {
    right: -10px;
  }
  .picker {
    margin: -6px 0 16px;
    padding: 10px;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--radius);
  }
  .picker ul {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(min(100%, 240px), 1fr));
    gap: 6px;
  }
  .picker button {
    width: 100%;
    text-align: left;
    font: inherit;
    padding: 8px 10px;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: var(--panel);
    color: var(--text);
    cursor: pointer;
    display: flex;
    flex-direction: column;
    gap: 2px;
  }
  .picker button:hover,
  .picker button:focus-visible {
    background: var(--hover);
  }
  .picker b {
    font-size: 13px;
  }
  .picker span {
    font-size: 12px;
    color: var(--muted);
  }
</style>
