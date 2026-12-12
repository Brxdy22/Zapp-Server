// dev139 "Report a problem": pure helpers (tested in report139.test.js). Used only by the lazy report chunks
// (ReportPick.svelte / report.js, Reports.svelte / ReportFix.svelte): nothing here is in the main bundle.

/** The five kinds, in menu order (labels: report.kind.<k>). Server: reports.py KINDS. */
export const KINDS = ['guide', 'timeout', 'dead', 'logo', 'name'];
export const NOTE_MAX = 200;
export const SEARCH_MS = 300; // debounce of the admin logo / EPG search boxes
/** Error codes the server answers 429/458/503/509 with: "provider busy", never a dead stream. */
export const BUSY_CODES = [429, 458, 503, 509];

/** A note is offered on the web only, never on a TV (no keyboard) and never for a kid profile. */
export const noteOk = ({ tv = false, kid = false } = {}) => !tv && !kid;

/** Player engine of channel cid, when it is the one playing: 'native' (TV Media3) | 'hls' (hls.js) | 'web'. */
export function engOf(cid, { playing = null, off = true, np = null, hls = null } = {}) {
  if (off || playing == null || playing !== cid) return null;
  return np ? 'native' : hls ? 'hls' : 'web';
}

/** POST /api/reports body: {cid, kind, note?, eng?}. Note trimmed, cut to NOTE_MAX, dropped when empty / not allowed. */
export function reportBody(cid, kind, { note = '', eng = null, tv = false, kid = false } = {}) {
  const b = { cid: Number(cid), kind };
  const n = noteOk({ tv, kid }) ? String(note || '').trim().slice(0, NOTE_MAX) : '';
  if (n) b.note = n;
  if (eng) b.eng = String(eng).slice(0, 16);
  return b;
}

/** POST /api/reports/{id}/apply body per action (contract). null = not valid (the UI keeps Apply off). */
export function applyBody(action, v) {
  switch (action) {
    case 'name': {
      const s = String(v ?? '').trim();
      return s && s.length <= 200 ? { action, value: s } : null;
    }
    case 'logo':
      if (v && Number.isInteger(v.logo_id)) return { action, value: { logo_id: v.logo_id } };
      if (v && typeof v.url === 'string' && /^https?:\/\/\S+$/i.test(v.url.trim())) return { action, value: { url: v.url.trim() } };
      return null;
    case 'epg':
      return Number.isInteger(v) ? { action, value: { epg_data_id: v } } : null;
    case 'stream_bottom':
    case 'stream_remove':
      return Number.isInteger(v) ? { action, value: { stream_id: v } } : null;
    default:
      return null;
  }
}

/** Which fixer a kind opens. */
export const fixOf = (kind) => (kind === 'timeout' || kind === 'dead' ? 'streams' : kind === 'guide' ? 'epg' : kind);

/** A stream whose failures are only busy codes: Move to bottom only, never Remove (server: 409 busy_stream). */
export const removeOk = (s) => !(s?.fail && s.fail.busy);

/** Guard text key ('num' channel 5000+, 'teamarr' channel), null when Apply is allowed. */
export const guardKey = (g) => (g === 'num' ? 'report.guardNum' : g === 'teamarr' ? 'report.guardTeamarr' : null);

/** Apply possible: no guard and the report is still open (or undone, to try another fix). */
export const canApply = (it) => !!it && !it.guard && (it.status === 'open' || it.status === 'undone');

/** Server error code -> report.err.<key> (unknown: generic). */
export function errKey(status, code) {
  if (status === 403) return 'report.err.admin';
  if (status === 429 || code === 'rate') return 'report.err.rate';
  const k = { guard_num: 'guardNum', guard_teamarr: 'guardTeamarr', busy_stream: 'busyStream', changed: 'changed', upstream: 'upstream', bad: 'bad' }[code];
  return k ? `report.err.${k}` : 'report.err.any';
}

/** List query string for the filter ('open' | 'all'). */
export const listUrl = (st) => `/api/reports?st=${st === 'all' ? 'all' : 'open'}`;
/** Search URL (logos | epg) or null for a blank query (no request). */
export function searchUrl(what, q) {
  const s = String(q ?? '').trim();
  return s ? `/api/reports/${what}?q=${encodeURIComponent(s)}` : null;
}

/** Debounce: the last call within ms runs. cancel() drops a pending one. */
export function debounce(fn, ms = SEARCH_MS, set = setTimeout, clear = clearTimeout) {
  let t = 0;
  const d = (...a) => {
    clear(t);
    t = set(() => fn(...a), ms);
  };
  d.cancel = () => clear(t);
  return d;
}

/** Relative "when" (unix s) for Intl.RelativeTimeFormat: [value, unit]. */
export function agoOf(sec, now = Date.now()) {
  const d = Math.max(0, Math.round(now / 1000 - sec));
  if (d < 60) return [-d, 'second'];
  if (d < 3600) return [-Math.floor(d / 60), 'minute'];
  if (d < 86400) return [-Math.floor(d / 3600), 'hour'];
  return [-Math.floor(d / 86400), 'day'];
}

/** One JSON call: {ok, status, d}. Never rejects (offline: status 0). */
export async function api(method, url, body, f = fetch) {
  try {
    const r = await f(url, body === undefined ? { method } : { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    let d = null;
    try {
      d = await r.json();
    } catch {}
    return { ok: r.ok, status: r.status, d };
  } catch {
    return { ok: false, status: 0, d: null };
  }
}
