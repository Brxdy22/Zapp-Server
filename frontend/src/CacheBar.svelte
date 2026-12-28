<script>
  // VOD seek bar: what of the file is on the server's disk. Asked only while the controls show; off after one
  // answer when the server's cache is off. Segments are absolute children of the track.
  import { apiOf, bars } from './dl.js';

  let { kind, id, show } = $props();
  let segs = $state.raw([]);
  let off = false;

  $effect(() => {
    if (!show || off || !id) return;
    const url = apiOf(kind, id);
    let timer = 0;
    let alive = true;
    const ask = async () => {
      try {
        if (!document.hidden) {
          const r = await fetch(url);
          const j = r.ok ? await r.json() : null;
          off = !j?.enabled;
          if (alive) segs = bars(j?.ranges);
        }
      } catch {
        /* offline */
      }
      if (alive && !off) timer = setTimeout(ask, 3000);
    };
    ask();
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  });
</script>

{#each segs as s, i (i)}
  <i style:left={`${s.left}%`} style:width={`${s.width}%`}></i>
{/each}

<style>
  i {
    position: absolute;
    top: 6px;
    height: 4px;
    background: rgba(255, 255, 255, 0.35);
    pointer-events: none;
  }
</style>
