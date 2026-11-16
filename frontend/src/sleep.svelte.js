// Sleep timer of the players (toolbox): one setTimeout while set, nothing otherwise. Firing pauses every
// <video> and closes the live player (the TV screen saver / sleep can take over). Session only.
import { exit } from './player.svelte.js';

export const SLEEP = $state({ at: 0 }); // ms epoch it fires, 0 = off
let tm = 0;

export function setSleep(min) {
  clearTimeout(tm);
  tm = 0;
  SLEEP.at = min > 0 ? Date.now() + min * 60000 : 0;
  if (min > 0) tm = setTimeout(fire, min * 60000);
}
function fire() {
  tm = 0;
  SLEEP.at = 0;
  for (const v of document.querySelectorAll('video')) v.pause();
  exit();
}
