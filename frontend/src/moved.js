// 404 backstop (0.6-dev76): Dispatcharr made a title again under a new id and the server knows it (vod_remap).
// Title pages get the new title's details under the old URL (its id differs), the player gets 404 {moved}.
// Both follow it here: the route is replaced (no new history entry, so Back never lands on the dead id), the
// page remounts on the new id from the details cache (no second request, no "not found" flash).
// Loop guard: a hop is followed once per session, never back to an id already left, at most MAX_HOPS deep.
export const MAX_HOPS = 4;
const hops = new Map(); // '<kind>:<old>' -> new id, this session

/** '#/vod/<kind>/<old>[/play][?q]' with the new id, or null when the hash is not that title's route. */
export function movedHash(hash, kind, old, nid) {
  const m = /^#\/vod\/(movie|series|episode)\/(\d+)(\/play)?(\?.*)?$/.exec(hash || '');
  if (!m || m[1] !== kind || Number(m[2]) !== old) return null;
  return `#/vod/${kind}/${nid}${m[3] || ''}${m[4] || ''}`;
}

/** May kind:old follow to nid? A positive integer, another id, never one already left (no cycle), a chain of at
 *  most MAX_HOPS hops. The same hop again (a remount) is fine. */
export function canFollow(kind, old, nid, map = hops) {
  if (!Number.isInteger(nid) || nid <= 0 || nid === old) return false;
  const k = `${kind}:`;
  if (map.has(k + old)) return map.get(k + old) === nid;
  if (map.has(k + nid)) return false; // nid was left before: going back is a loop
  let depth = 1;
  for (let cur = old, p; (p = prevOf(map, k, cur)) != null; cur = p) if (++depth > MAX_HOPS) return false;
  return true;
}

function prevOf(map, k, id) {
  for (const [key, v] of map) if (v === id && key.startsWith(k)) return Number(key.slice(k.length));
  return null;
}

/** Route of kind:old follows nid (location.replace fires hashchange, App remounts). False = not followed. */
export function follow(kind, old, nid, loc = globalThis.location, map = hops) {
  if (!canFollow(kind, old, nid, map)) return false;
  const h = movedHash(loc?.hash, kind, old, nid);
  if (!h) return false; // the route moved on already (another page): nothing to follow
  map.set(`${kind}:${old}`, nid);
  keepLastEp(kind, old, nid);
  loc.replace(h);
  return true;
}

// dev77: the lastEp memory of a followed series / episode moves with it (no request; its small chunk loads
// only on this rare path)
function keepLastEp(kind, old, nid) {
  if (kind === 'movie' || !globalThis.localStorage) return;
  import('./syncfix.js').then((m) => m.lastEpMoved(globalThis.localStorage, kind, old, nid)).catch(() => {});
}

/** Player: follow the route when it is this title's play route, else (mini player) switch V in place. */
export function followPlay(kind, old, nid, V, loc = globalThis.location, map = hops) {
  if (follow(kind, old, nid, loc, map)) return true;
  if (!canFollow(kind, old, nid, map) || V.id !== old || V.kind !== kind) return false;
  map.set(`${kind}:${old}`, nid);
  keepLastEp(kind, old, nid);
  V.id = nid;
  return true;
}
