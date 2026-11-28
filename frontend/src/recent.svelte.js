// Recent channels (newest first) per profile, in localStorage zapp.recent[.p<id>]. Fed by one effect on the
// playing channel (no player code involved); used by the Guide's Recent row and the Backspace key.
import { untrack } from 'svelte';
import { P, play } from './player.svelte.js';
import { D } from './data.svelte.js';
import { sfx } from './profiles.svelte.js';
import { TV } from './tv.js';
import { pushRecent, readRecent, lastOf } from './c3-core.js';
import { seenPush, seenRead } from './chorder.js';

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

// dev110 (F2): seen time per channel for the guide's "Last watched" sort (up to 300, this browser + profile).
// Plain object, not state: the guide takes a snapshot when the sort / group changes (no reorder while zapping).
const SKEY = `zapp.seen${sfx}`;
export const SEEN = { map: null };
export function seenMap() {
  if (!SEEN.map) {
    let raw = null;
    try {
      raw = JSON.parse(localStorage.getItem(SKEY) || 'null');
    } catch {}
    SEEN.map = seenRead(raw, RC.list);
  }
  return SEEN.map;
}

$effect.root(() => {
  $effect(() => {
    const ch = P.ch;
    if (!ch) return;
    untrack(() => {
      SEEN.map = seenPush(seenMap(), ch.id, Date.now());
      try {
        localStorage.setItem(SKEY, JSON.stringify(SEEN.map));
      } catch {}
      const next = pushRecent(RC.list, ch);
      if (next === RC.list) return;
      RC.list = next;
      try {
        localStorage.setItem(KEY, JSON.stringify(next));
      } catch {}
    });
  });
});

// Hidden channels (gone from D.channels once it loaded) never show as recent
export function shownRecent() {
  if (!D.loaded) return RC.list;
  const ids = new Set(D.channels.map((c) => c.id));
  return RC.list.filter((c) => ids.has(c.id));
}
export const lastChannel = () => lastOf(shownRecent(), P.ch?.id);

/** Play a channel by id: the Live page follows its route; elsewhere the mini player switches. */
export function goChannel(c) {
  if (!c) return;
  const full = D.channels.find((x) => x.id === c.id);
  const h = `#/live/${c.id}`;
  if (TV && /^#\/live(\/|$|\?)/.test(location.hash)) location.replace(h); // TV: Back leaves Live, never steps channels
  else if (/^#\/live(\/|$|\?)/.test(location.hash) || !full) location.hash = h;
  else play(full);
}
