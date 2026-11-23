// Continue watching management + watched marks, shared by the title pages, the Dashboard and the Movies /
// Series Continue watching cards. Server side per profile: POST /api/vod/watched (resume row at the end or
// back to 0, the played marks follow) and POST /api/vod/continue/hide (out of Continue watching, resume spot
// kept, back once played again). The played marks (PL) change at once (optimistic), then reload.
// AM: the one open action menu (ActMenu.svelte, lazy, mounted by App): anchor element + items.
import { untrack } from 'svelte';
import { PL, loadPlayed, VG } from './vod.svelte.js';

export const CW = $state({ n: 0 }); // bumps on a change: Continue watching lists reload
// dev76: an index build finished or moved ids (VG): mounted Continue watching lists reload (stale cards go)
$effect.root(() => {
  let g = VG.n + VG.mv * 1e6;
  $effect(() => {
    const x = VG.n + VG.mv * 1e6;
    if (x !== g) untrack(() => CW.n++);
    g = x;
  });
});
export const AM = $state({ anchor: null, back: null, items: [], n: 0 });

const post = (url, body) =>
  fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }).then((r) => {
    if (!r.ok) throw new Error(String(r.status));
  });

function after() {
  CW.n++;
  loadPlayed(true);
}

/** items: [{kind: 'movie'|'episode', id, sid?}] */
export function markWatched(items, watched) {
  if (!items.length) return Promise.resolve();
  const now = Math.floor(Date.now() / 1000);
  const d = { m: { ...PL.d.m }, e: { ...PL.d.e } };
  for (const x of items) {
    if (x.kind === 'movie') {
      if (watched) d.m[x.id] = [1, now, 0];
      else delete d.m[x.id];
    } else if (watched) d.e[x.id] = [1, now, x.sid ?? null, 0];
    else delete d.e[x.id];
  }
  PL.d = d;
  return post('/api/vod/watched', { watched, items: items.map((x) => (x.kind === 'episode' ? { kind: 'episode', id: x.id, sid: x.sid ?? null } : { kind: 'movie', id: x.id })) })
    .catch(() => {})
    .finally(after);
}

/** Out of Continue watching: a movie, a whole series (sid), or an episode with no series */
export function hideCont(kind, id) {
  return post('/api/vod/continue/hide', { kind, id })
    .catch(() => {})
    .finally(after);
}

// a Continue watching card ({kind, id, sid?}) -> what to hide
export const contKey = (c) => (c.kind === 'episode' ? (c.sid ? ['series', c.sid] : ['episode', c.id]) : ['movie', c.id]);

export const isWatched = (kind, id) => (kind === 'movie' ? PL.d.m[id] : PL.d.e[id])?.[0] >= 1;

// anchor: where the menu sits; back: what gets focus when it closes (default the anchor; the Guide grid
// places it at the picked cell but keeps focus on the grid)
export function openActs(anchor, items, back = null) {
  AM.anchor = anchor;
  AM.back = back;
  AM.items = items;
  AM.n++;
}
export function closeActs() {
  AM.anchor = null;
  AM.back = null;
  AM.items = [];
}
