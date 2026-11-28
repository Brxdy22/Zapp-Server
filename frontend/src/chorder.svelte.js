// dev110 (F2): live state around chorder.js: the profile's custom channel order (P.prefs.chanOrder, saved with
// putPref), the guide sort (Number / Last watched: this browser + profile, localStorage like the VOD sort) and
// the seen times for Last watched (fed in recent.svelte.js, this browser; no request).
import { P, sfx } from './profiles.svelte.js';
import { putPref } from './prefput.js';
import { okSort, withOrder, renameKey } from './chorder.js';

const SK = `zapp.chsort${sfx}`;
const lsGet = (k) => {
  try {
    return localStorage.getItem(k);
  } catch {
    return null;
  }
};

class Co {
  sort = $state(okSort(lsGet(SK)));
}
export const CO = new Co();

export function setChSort(s) {
  CO.sort = okSort(s);
  try {
    if (CO.sort === 'num') localStorage.removeItem(SK);
    else localStorage.setItem(SK, CO.sort);
  } catch {}
}

/** The stored order map (read in $derived: P.prefs is state). */
export const orders = () => P.prefs?.chanOrder || null;

/** Save key k's order (empty = default again). Resolves true when the server took it. */
export const saveOrder = (k, ord) => putPref('chanOrder', withOrder(orders(), k, ord));

/** A collection renamed (from -> to key) or deleted (to null): its order follows / goes. */
export function moveOrderKey(from, to) {
  const m = orders();
  const next = renameKey(m, from, to);
  if (next !== m) putPref('chanOrder', next);
}
