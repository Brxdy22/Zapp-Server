// Live audio choice, kept tiny: it is part of the main bundle (player.svelte.js). The server job of a
// channel picks its audio track: `a=<n>` = the track the user picked for that channel this session,
// else `al=<code>` = Settings audio language (applies when the channel's job starts).
import { S } from './settings.svelte.js';

export const pickedAudio = new Map(); // channel id -> audio track index

export function liveQuery(id) {
  const a = pickedAudio.get(id);
  if (a != null) return `&a=${a}`;
  return /^[a-z]{2,3}$/.test(S.audioLang) ? `&al=${S.audioLang}` : '';
}
