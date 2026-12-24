// dev140 "Live now + score chips": pure helpers (tested in sports140.test.js) for the lazy chunks
// (sports.svelte.js, LiveNow.svelte, SportsSettings.svelte, the TV channel list).
// The bits the main bundle needs (spstate.svelte.js) live in spcore.js (re-exported here for the tests): a
// module shared by the main bundle and lazy chunks lands whole in the main bundle.
// Ev shape: see the API contract (GET /api/sports/now): cid num name lg a h aa ha as hs st clk t close fin late ka kh.

import { alertsOn } from './spcore.js';
export { POLL_MS, spWant, spUrl, ownPoll, alertsOn, spOfStatus } from './spcore.js';

export const NOW_URL = '/api/sports/now';
export const TEAMS_URL = '/api/sports/teams';
export const FOLLOW_MAX = 50;
export const FOLLOW_RE = /^[a-z0-9-]{1,20}:[a-z0-9.-]{1,60}:[A-Za-z0-9&.'-]{1,12}$/;

const hasScore = (e) => Number.isFinite(e?.as) && Number.isFinite(e?.hs);
/** Short team label: the abbrev, else the first 3 letters of the name (upper case). */
export const abbr = (ab, name) => (ab ? String(ab) : String(name || '').replace(/[^A-Za-z0-9]/g, '').slice(0, 3).toUpperCase());

/** Chip text "AWY 21-17 HOM Q3 4:12" ('' = no chip: not in progress / final, or no score data). */
export function chipText(e, finalLabel = 'Final') {
  if (!e || (e.st !== 'in' && e.st !== 'post') || !hasScore(e)) return '';
  const clk = e.clk || (e.st === 'post' ? finalLabel : '');
  return `${abbr(e.aa, e.a)} ${e.as}-${e.hs} ${abbr(e.ha, e.h)}${clk ? ' ' + clk : ''}`;
}

/** Chip of one Ev: {txt, fin, close} or null. */
export function chipOf(e, finalLabel) {
  const txt = chipText(e, finalLabel);
  return txt ? { txt, fin: e.st === 'post', close: !!e.close && e.st === 'in' } : null;
}

/** cid -> chip (one lookup per visible row). Frozen plain object: rows read it, never write. */
export function chipMap(evs, finalLabel) {
  const m = {};
  for (const e of evs || []) {
    const c = chipOf(e, finalLabel);
    if (c && m[e.cid] == null) m[e.cid] = c;
  }
  return Object.freeze(m);
}

const RANK = { in: 0, '': 1, pre: 1, post: 2 };
/** Live now list: in progress (least time left first = highest pg, then close, then by start), then pre / unknown by start, finals last (when
 *  finals) and dimmed by the view. Stable for ties (server order). */
export function liveList(evs, { finals = true } = {}) {
  const l = (evs || []).filter((e) => e && e.cid != null && (e.st in RANK) && (finals || e.st !== 'post'));
  const start = (e) => (e.t > 0 ? e.t : Infinity);
  return l
    .map((e, i) => [e, i])
    .sort(([a, i], [b, j]) => {
      const ra = RANK[a.st], rb = RANK[b.st];
      if (ra !== rb) return ra - rb;
      if (ra === 0) {
        const d = (typeof b.pg === 'number' ? b.pg : -1) - (typeof a.pg === 'number' ? a.pg : -1); // least time left first
        if (d) return d;
        if (!!a.close !== !!b.close) return a.close ? -1 : 1;
      }
      if (ra === 2) return (b.fin || 0) - (a.fin || 0) || i - j; // newest final first
      return start(a) - start(b) || i - j;
    })
    .map(([e]) => e);
}
/** One card per game: events with the same league + teams + start (Teamarr makes one channel per team feed) merge into the first;
 *  its `fs` lists every feed (event objects). Events without both teams stay alone. */
export function mergeFeeds(l) {
  const m = new Map();
  const out = [];
  for (const e of l || []) {
    const k = e.a && e.h ? `${e.league || e.lg || ''}|${e.a}|${e.h}|${e.t || 0}` : '';
    const f = k && m.get(k);
    if (f) f.fs.push(e);
    else {
      const r = { ...e, fs: [e] };
      if (k) m.set(k, r);
      out.push(r);
    }
  }
  return out;
}
/** [key, event] per card: unique even when one channel carries two games (a final and the next one). */
export function cardKeys(l) {
  const n = new Map();
  return (l || []).map((e) => {
    const b = `${e.cid}|${e.t || 0}|${e.a || ''}|${e.h || ''}`;
    const c = n.get(b) || 0;
    n.set(b, c + 1);
    return [c ? `${b}#${c}` : b, e];
  });
}
/** Card stripe stage: pre | white (just started) | blue (about halfway) | orange (late) | red (late and close) | fin.
 *  e.pg = server progress 0-100; unknown on a live game = white. */
export function stage(e) {
  if (!e) return 'pre';
  if (e.st === 'post') return 'fin';
  if (e.st !== 'in') return 'pre';
  const pg = typeof e.pg === 'number' ? e.pg : 0;
  const late = !!e.late || pg >= 65;
  if (late) return e.close ? 'red' : 'orange';
  return pg >= 30 ? 'blue' : 'white';
}
/** Sections for the Live now view: [{id, lg, n, items}] per league, in first-seen order (list order). */
export function leagueGroups(l) {
  const m = new Map();
  for (const [k, e] of l || []) {
    const id = e.league || e.lg || '';
    let g = m.get(id);
    if (!g) m.set(id, (g = { id, lg: e.lg || e.league || '', sport: e.sport || '', n: 0, items: [] }));
    g.items.push([k, e]);
    if (e.st !== 'post') g.n++;
  }
  return [...m.values()];
}
/** Live now pill count: events not final. */
export const liveCount = (evs) => mergeFeeds((evs || []).filter((e) => e && e.st !== 'post')).length;

/** "Away @ Home" (names; falls back to the channel name when the map had no teams). */
/** Feed label of one channel in a merged game, as Teamarr names it: the channel name's trailing '(...)' tag
 *  ('NBA | GS/LAC (Warriors Feed)' -> '(Warriors Feed)'). No tag (a national broadcast) = '(National Feed)',
 *  numbered from the 2nd untagged feed of the game on ('(National Feed 2)'). fs = the game's feeds. */
const TAG_RE = /\(([^()]*[^()\s][^()]*)\)\s*$/;
/** Fight-card part in an untagged channel name ('Boxing Prelims' -> 'Prelims'); its sibling without one = 'Main Card'. */
const SEG_RE = /\b(early prelims|prelims|main card|undercard)\b/i;
const seg = (x) => {
  const m = String(x?.name || '').match(SEG_RE);
  return m ? m[1].toLowerCase().replace(/\b\w/g, (c) => c.toUpperCase()) : '';
};
export function feedTag(f, fs = null) {
  const m = String(f?.name || '').match(TAG_RE);
  if (m) return `(${m[1].trim()})`;
  const s = seg(f);
  if (s) return `(${s})`;
  const all = Array.isArray(fs) ? fs : [];
  if (all.some(seg)) return '(Main Card)';
  const n = all.filter((x) => !TAG_RE.test(String(x?.name || ''))).indexOf(f);
  return n > 0 ? `(National Feed ${n + 1})` : '(National Feed)';
}
/** Sports where the two sides are fighters: "Home vs Away" as Teamarr names the event, not "Away @ Home". */
const VS = new Set(['boxing', 'mma', 'fighting', 'wrestling']);
export const matchup = (e) => (e?.a && e?.h ? (VS.has(e.sport) ? `${e.h} vs ${e.a}` : `${e.a} @ ${e.h}`) : e?.name || '');
/** Score line for a card ('' = none). */
export const scoreLine = (e) => (hasScore(e) && (e.st === 'in' || e.st === 'post') ? `${e.as}-${e.hs}` : '');


/** Clean a follow list: valid keys, unique, at most FOLLOW_MAX. */
export const cleanFollow = (l) => [...new Set((Array.isArray(l) ? l : []).filter((k) => typeof k === 'string' && FOLLOW_RE.test(k)))].slice(0, FOLLOW_MAX);
const followed = (e, set) => (e.ka && set.has(e.ka)) || (e.kh && set.has(e.kh));

/**
 * Alert diff of one fresh /now answer. prev: Map cid -> Ev of the previous answer, or null (first answer after
 * load: seed only, no toasts; close-late games already on are marked seen so they never toast later).
 * seen: Set of 'cid:kind' already alerted this page life (mutated). Returns [{cid, kind: 'start'|'close', ev}].
 */
export function alertDiff(prev, evs, follow, seen, { kid = false } = {}) {
  if (!alertsOn(follow, kid)) return [];
  const set = new Set(follow);
  const out = [];
  for (const e of evs || []) {
    if (!e || e.cid == null || !followed(e, set) || e.st !== 'in') continue;
    const was = prev ? prev.get(e.cid) : null;
    if (prev && was?.st === 'pre' && !seen.has(`${e.cid}:start`)) {
      seen.add(`${e.cid}:start`);
      out.push({ cid: e.cid, kind: 'start', ev: e });
    }
    if (e.late && e.close && !seen.has(`${e.cid}:close`)) {
      seen.add(`${e.cid}:close`);
      if (prev) out.push({ cid: e.cid, kind: 'close', ev: e });
    }
  }
  return out;
}
/** cid -> Ev map of an answer (the next alertDiff's prev). */
export const evMap = (evs) => new Map((evs || []).filter((e) => e && e.cid != null).map((e) => [e.cid, e]));

/** fetch init for GET /api/sports/now (If-None-Match when an ETag is known; no HTTP cache in between). */
export const nowInit = (etag) => ({ cache: 'no-store', headers: etag ? { 'If-None-Match': etag } : {} });

/** Teams list grouped by league for Settings > Sports: [{lg, teams: [{k, n}]}] (server order kept). */
export function teamGroups(teams) {
  const out = [];
  let cur = null;
  for (const x of teams || []) {
    if (!x || !FOLLOW_RE.test(x.k || '')) continue;
    if (!cur || cur.lg !== x.lg) out.push((cur = { lg: x.lg || '', teams: [] }));
    cur.teams.push({ k: x.k, n: x.n || x.k });
  }
  return out;
}
/** Toggle key k in the follow list (bounded). */
export function toggleFollow(list, k, on) {
  const l = cleanFollow(list).filter((x) => x !== k);
  return on && FOLLOW_RE.test(k) ? cleanFollow([...l, k]) : l;
}
