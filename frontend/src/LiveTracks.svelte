<script>
  // Track menu of the live player (active tile). Lazy chunk, loaded by Player.svelte when a channel plays.
  import TrackMenu from './TrackMenu.svelte';
  import { liveCtl } from './livectl.js';

  let { look = 'overlay' } = $props();
  const ctl = liveCtl();
</script>

<TrackMenu {ctl} {look} />
