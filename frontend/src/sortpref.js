// Sort by of the Movies and Series tabs: the last menu pick per tab (movie | series) and profile, in
// localStorage (read synchronously at mount: no request before first paint). Links that name a sort
// (Dashboard "Top" rows) open at theirs without changing it. Default: vodfilter DEF_SORT (Most popular).
import { DEF_SORT, REL, okSort } from './vodfilter.js';
import { sfx } from './profiles.svelte.js';

const key = (kind) => `zapp.sort.${kind}${sfx}`;
export function savedSort(kind) {
  try {
    return okSort(localStorage.getItem(key(kind)) || DEF_SORT);
  } catch {
    return DEF_SORT;
  }
}
export function saveSort(kind, s) {
  if (s === REL) return; // Best match belongs to a search, not a default
  try {
    if (s === DEF_SORT) localStorage.removeItem(key(kind));
    else localStorage.setItem(key(kind), s);
  } catch {}
}
