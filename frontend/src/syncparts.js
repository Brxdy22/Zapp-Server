// Settings sync panel rows (SyncParts.svelte, dev77), from GET /api/sync/parts. Pure, tested.
export const PARTS = ['ch', 'epg', 'app', 'acct', 'movie', 'series']; // labels: settings.dsync.p_<part>

/** [{part, checked, changed, ago, building}] in panel order; parts the server does not run are left out.
 *  ago: s since the last check (null = not checked since Zapp started). */
export function partRows(d, now) {
  const p = d?.parts || {};
  return PARTS.filter((k) => p[k]).map((k) => {
    const x = p[k];
    const checked = +x.checked || 0;
    return { part: k, checked, changed: +x.changed || 0, ago: checked ? Math.max(0, now - checked) : null,
      building: !!x.building };
  });
}

/** One remap line per kind: {kind, moved (last build), pending (titles waiting for a match), total (moved so
 *  far), at}; null when all three are 0. */
export function remapLine(d, kind) {
  const r = d?.remap?.[kind];
  const tt = d?.titles?.[kind] || {};
  const pending = tt.pending || 0;
  const total = tt.moved || 0;
  const moved = r?.mapped || 0;
  if (!moved && !pending && !total) return null; // nothing moved or waiting: one shared line instead
  return { kind, moved, pending, total, at: r?.at || 0 };
}
