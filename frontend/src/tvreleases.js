// 1.1-dev13: Settings > TV app "GitHub releases" picker, pure helpers (tested in tvreleases13.test.js). Only
// TvAppSettings.svelte (lazy chunk) imports this. The list comes from GET /api/tvapp/releases (loaded on first open
// of the select, never on page load); POST /api/tvapp/fetch {tag} stores one release (server checks sha256 + APK).
import { okVersion } from './tvapp.js';

const norm = (v) => String(v ?? '').trim().replace(/^[vV]/, '');

/** numeric compare of two versions per part (1.10 > 1.9, 1.2 == 1.2.0) -> -1 | 0 | 1; null when one is not a version */
export function cmpVer(a, b) {
  const x = norm(a), y = norm(b);
  if (!okVersion(x) || !okVersion(y)) return null;
  const p = x.split('.').map(Number), q = y.split('.').map(Number);
  for (let i = 0; i < Math.max(p.length, q.length); i++) {
    const d = (p[i] || 0) - (q[i] || 0);
    if (d) return d < 0 ? -1 : 1;
  }
  return 0;
}

/** the release can not go on TVs: the server says not newer, or its version is not above the stored one */
export function isOlder(it, curVer) {
  if (!it || it.stored) return false;
  if (it.newer === false) return true;
  const c = it.version ? cmpVer(it.version, curVer) : null;
  return c !== null && c <= 0;
}

/** ISO date -> YYYY-MM-DD ('' when missing / odd) */
export const day = (iso) => (/^\d{4}-\d{2}-\d{2}/.test(String(iso ?? '')) ? String(iso).slice(0, 10) : '');

/** one release item -> option {value, tag, date, marks (i18n keys under tvapp.gh.mark.), disabled, why, cur} where
 *  why = {key, vars?} (i18n) | {text} (the server's short English note) | null. 1.1-dev14: stored / older rows say
 *  why with the stored version ("Same as stored 1.2.1", "Older than stored 1.2.1"); Zapp never goes backwards. */
export function relOpt(it, curVer) {
  const tag = String(it?.tag ?? '');
  const marks = [];
  if (it?.latest) marks.push('latest');
  if (it?.prerelease) marks.push('pre');
  let why = null;
  const cur = okVersion(norm(curVer)) ? norm(curVer) : '';
  if (it?.stored) {
    marks.push('stored');
    why = cur ? { key: 'tvapp.gh.whySame', vars: { v: cur } } : { key: 'tvapp.gh.whyStored' };
  } else if (isOlder(it, curVer)) {
    marks.push('older');
    // same version string but not the stored build (1.2 vs 1.2.0): still "same as stored"
    why = !cur ? { key: 'tvapp.gh.whyOlder' }
      : cmpVer(it?.version, cur) === 0 ? { key: 'tvapp.gh.whySame', vars: { v: cur } }
        : { key: 'tvapp.gh.whyOlderThan', vars: { v: cur } };
  }
  if (!why && (!it?.has_apk || !it?.has_sha))
    why = it?.note ? { text: String(it.note) } : { key: it?.has_apk ? 'tvapp.gh.noSha' : 'tvapp.gh.noApk' };
  return { value: tag, tag, date: day(it?.published), marks, disabled: !!why || !tag, why, cur };
}

/** all items -> options (server order: newest first) */
export const relOpts = (items, curVer) => (Array.isArray(items) ? items.map((it) => relOpt(it, curVer)) : []);

/** option label: "v1.2 (2026-12-16) — latest, stored"; tr = i18n t; a server note is added for asset problems.
 *  1.1-dev14: an older row reads "older than stored 1.2.1" (option tooltips do not show on every browser / TV) */
export function relLabel(o, tr) {
  const extra = o.marks.map((m) =>
    m === 'older' && o.cur ? tr(o.why?.key === 'tvapp.gh.whySame' ? 'tvapp.gh.mark.same' : 'tvapp.gh.mark.olderThan', { v: o.cur })
      : tr(`tvapp.gh.mark.${m}`));
  if (o.why?.text) extra.push(o.why.text);
  return `${o.tag}${o.date ? ` (${o.date})` : ''}${extra.length ? ` — ${extra.join(', ')}` : ''}`;
}

/** reason text of a disabled option ('' when enabled) */
export const whyText = (o, tr) => (!o?.why ? '' : o.why.text || tr(o.why.key, o.why.vars));

/** 1.1-dev14: the list has a row grayed out because it is the stored version or older (the "never backwards" line) */
export const anyBack = (opts) => (Array.isArray(opts) ? opts : []).some((o) => o.marks.includes('older') || o.marks.includes('stored'));

/** first option that can be fetched ('' when none) */
export const pickFirst = (opts) => opts.find((o) => !o.disabled)?.value || '';

/** after a fetch / upload: mark the stored release (by tag, else by version) and clear the others */
export const markStored = (items, tag, version) =>
  (Array.isArray(items) ? items : []).map((x) => ({
    ...x,
    stored: (!!tag && x.tag === tag) || (!tag && !!version && cmpVer(x.version, version) === 0),
  }));

/** releases list / fetch error -> [i18n key, params]; the server's own text wins when it sent one */
export function relErr(status, body) {
  if (body && typeof body.error === 'string' && body.error) return ['tvapp.errServer', { error: body.error }];
  if (status === 429) return ['tvapp.gh.errRate', {}];
  if (status === 502) return ['tvapp.gh.errGh', {}];
  if (status === 503) return ['tvapp.gh.errReady', {}];
  if (status === 404) return ['tvapp.gh.errMissing', {}];
  if (status === 409) return ['tvapp.gh.errBusy', {}];
  if (status === 403) return ['tvapp.errAdmin', {}];
  return ['common.failedHttp', { status }];
}

/** success line of an upload (j.upload {versionName, versionCode}) or a fetch (j.result {version, code}):
 *  "Stored 1.2 (34), read from the APK."; falls back to the stored view, null when nothing known */
export function storedKey(j) {
  const u = j?.upload, r = j?.result;
  const v = u?.versionName ?? r?.version ?? j?.current?.versionName;
  const code = u?.versionCode ?? r?.code ?? j?.current?.versionCode;
  if (!v) return null;
  return code != null ? ['tvapp.storedApk', { v: String(v), code: String(code) }] : ['tvapp.uploaded', { v: String(v) }];
}
