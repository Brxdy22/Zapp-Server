// 1.1.2: Continue watching membership for menus (title page More, grid right-click / hold): the server list,
// cached per CW change (30 s at most), titles just hidden (watch.svelte.js GONE) left out. Own small module so the
// main bundle (watch.svelte.js) stays as it was. A profile switch reloads the page: no per-profile key needed.
import { CW, isGone } from './watch.svelte.js';

/** card {kind, id, sid?} -> 'movie:<id>' | 'series:<sid>' | 'episode:<id>' (an episode with no series) */
export const contKeyOf = (c) => (c.kind === 'movie' ? `movie:${c.id}` : c.sid ? `series:${c.sid}` : `episode:${c.id}`);

let cw = null,
  cwN = -1,
  cwAt = 0;
/** -> Promise<Set of keys | null> (null: list not loaded, e.g. offline) */
export function contSet() {
  if (!(cw && cwN === CW.n && Date.now() - cwAt < 30000)) {
    cwN = CW.n;
    cwAt = Date.now();
    cw = fetch('/api/vod/continue')
      .then((r) => (r.ok ? r.json() : []))
      .then((d) => new Set((Array.isArray(d) ? d : []).map(contKeyOf)))
      .catch(() => {
        cwAt = 0; // next menu retries
        return null;
      });
  }
  return cw.then((s) => (s ? new Set([...s].filter((k) => !isGone(...k.split(':')))) : s));
}

/** kind 'movie' | 'series' | 'episode' -> Promise<true | false | null> (null: unknown, offline) */
export const contHas = (kind, id) => contSet().then((s) => (s ? s.has(`${kind}:${id}`) : null));
