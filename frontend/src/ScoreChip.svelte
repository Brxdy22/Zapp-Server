<script>
  // dev140: score chip "AWY 21-17 HOM Q3" on guide / TV channel list rows of event channels. c = SP.map[cid]
  // ({txt, fin, close}): the row does one lookup; nothing runs here. Finals dim until the server drops them.
  let { c } = $props();
</script>

<span class="sc" class:fin={c.fin} class:close={c.close}>{c.txt}</span>

<style>
  .sc {
    display: inline-block;
    max-width: 100%;
    box-sizing: border-box;
    padding: 0 5px;
    border-radius: 4px;
    background: var(--accent);
    color: var(--on-accent, #fff);
    font-size: 0.72rem;
    font-weight: 600;
    line-height: 1.5;
    font-variant-numeric: tabular-nums;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    vertical-align: middle;
  }
  .fin {
    background: rgb(128 128 128 / 0.45);
    color: inherit;
  }
  .close {
    box-shadow: inset 0 0 0 1px currentColor;
  }
</style>
