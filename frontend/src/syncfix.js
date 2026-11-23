// dev77 unified sync leftovers (pure, testable):
// 1. lastEp memory (localStorage 'zapp.lastep<sfx>.<series id>' = {e: episode id, done, t}) follows ids Dispatcharr
//    made again: one POST /api/vod/remap only when the status says ids moved after this browser last looked
//    (dw.vod.mvat > 'zapp.remap.at') AND it holds lastEp keys; a followed title page moves its key at once.
// Lazy chunk: data.svelte.js loads it only when the status says ids moved since this browser's last look;
// moved.js only when a page follows a moved id.
const KEY = /^zapp\.lastep((?:\.p\d+)?)\.(\d+)$/;
export const SEEN = 'zapp.remap.at';

/** [{key, sfx, sid, v}] of every lastEp entry (all profiles) in storage. */
export function lastEpKeys(ls) {
  const out = [];
  try {
    for (let i = 0; i < ls.length; i++) {
      const k = ls.key(i);
      const m = k && KEY.exec(k);
      if (!m) continue;
      let v = null;
      try {
        v = JSON.parse(ls.getItem(k) || 'null');
      } catch {}
      if (v && typeof v === 'object') out.push({ key: k, sfx: m[1], sid: +m[2], v });
    }
  } catch {}
  return out;
}

/** Rewrite lastEp entries: series {old: new} moves the key, episode {old: new} the stored episode. A key already
 *  there under the new id wins when it is newer. -> entries changed. */
export function migrateLastEp(ls, series = {}, episode = {}) {
  let n = 0;
  for (const { key, sfx, sid, v } of lastEpKeys(ls)) {
    const ns = series[sid] ?? sid;
    const ne = v.e != null && episode[v.e] != null ? episode[v.e] : v.e;
    if (ns === sid && ne === v.e) continue;
    const nv = { ...v, e: ne };
    const nk = `zapp.lastep${sfx}.${ns}`;
    try {
      if (nk !== key) {
        let cur = null;
        try {
          cur = JSON.parse(ls.getItem(nk) || 'null');
        } catch {}
        if (!cur || (cur.t || 0) < (nv.t || 0)) ls.setItem(nk, JSON.stringify(nv));
        ls.removeItem(key);
      } else ls.setItem(key, JSON.stringify(nv));
      n++;
    } catch {}
  }
  return n;
}

/** The POST /api/vod/remap body for this storage, or null when there is nothing to ask (no request). */
export function remapAsk(ls) {
  const ks = lastEpKeys(ls);
  if (!ks.length) return null;
  const series = [...new Set(ks.map((k) => k.sid))].slice(0, 500);
  const episode = [...new Set(ks.map((k) => k.v.e).filter(Number.isInteger))].slice(0, 500);
  return { series, episode };
}

/** Should this browser ask (status mvat vs. its last look)? First look with keys: yes once; no keys: never. */
export function remapDue(mvat, seen) {
  if (!mvat) return false;
  return !(seen > 0) || mvat > seen;
}

/** One status: ask when due and keys exist, apply, remember mvat. fetchJson(url, body) -> {series, episode}. */
export async function remapLastEp(mvat, ls, fetchJson) {
  let seen = 0;
  try {
    seen = +(ls.getItem(SEEN) || 0);
  } catch {}
  if (!remapDue(mvat, seen)) return 0;
  const body = remapAsk(ls);
  let n = 0;
  if (body) {
    const d = await fetchJson('/api/vod/remap', body);
    if (!d) return 0; // failed: ask again on a later status
    n = migrateLastEp(ls, d.series || {}, d.episode || {});
  }
  try {
    ls.setItem(SEEN, String(mvat));
  } catch {}
  return n;
}

/** A title page followed kind:old -> nid (moved.js): its lastEp entries follow at once (no request). */
export function lastEpMoved(ls, kind, old, nid) {
  if (kind === 'series') return migrateLastEp(ls, { [old]: nid }, {});
  if (kind === 'episode') return migrateLastEp(ls, {}, { [old]: nid });
  return 0;
}
