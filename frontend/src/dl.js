// Download for later (VOD disk cache, VOD_CACHE=1 server side): pure helpers, no DOM.
export const apiOf = (kind, id) => `/api/vod/${kind === 'episode' ? 'episodes' : 'movies'}/${id}/download`;
export const find = (items, kind, id) => items.find((x) => x.kind === kind && x.id === id) || null;
export const active = (items) => items.some((x) => x.state === 'queued' || x.state === 'downloading');
/** i18n key + vars of an item's state (null item: the plain Download button). */
export function stateText(it) {
  if (!it) return ['title.dlSave'];
  if (it.state === 'downloading') return ['title.dlPct', { n: it.pct }];
  if (it.state === 'ready') return ['title.dlReady'];
  if (it.state === 'failed') return ['title.dlFailed'];
  return ['title.dlQueued'];
}
/** Cached [from, to] fractions -> track segments (%), slivers dropped. */
export const bars = (ranges) =>
  (ranges || []).filter(([a, b]) => b - a > 0.002).map(([a, b]) => ({ left: a * 100, width: (b - a) * 100 }));
