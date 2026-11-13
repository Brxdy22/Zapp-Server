// Recent channels (newest first) per profile, in localStorage zapp.recent[.p<id>]. Fed by one effect on the
// playing channel (no player code involved); used by the Guide's Recent row and the Backspace key.
import { untrack } from 'svelte';
import { P, play } from './player.svelte.js';
import { D } from './data.svelte.js';
import { sfx } from './profiles.svelte.js';
import { pushRecent, readRecent, lastOf } from './c3-core.js';

const KEY = `zapp.recent${sfx}`;
const read = () => {
  try {
    return readRecent(JSON.parse(localStorage.getItem(KEY) || '[]'));
  } catch {
    return [];
  }
};

class Recent {
  list = $state.raw(read());
}
export const RC = new Recent();

$effect.root(() => {
  $effect(() => {
    const ch = P.ch;
    if (!ch) return;
    untrack(() => {
      const next = pushRecent(RC.list, ch);
      if (next === RC.list) return;
      RC.list = next;
      try {
        localStorage.setItem(KEY, JSON.stringify(next));
      } catch {}
    });
  });
});

export const lastChannel = () => lastOf(RC.list, P.ch?.id);

/** Play a channel by id: the Live page follows its route; elsewhere the mini player switches. */
export function goChannel(c) {
  if (!c) return;
  const full = D.channels.find((x) => x.id === c.id);
  if (/^#\/live(\/|$|\?)/.test(location.hash) || !full) location.hash = `#/live/${c.id}`;
  else play(full);
}
