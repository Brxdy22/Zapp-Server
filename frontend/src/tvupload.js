// 1.1-dev10: Settings > TV app upload form helpers (pure, tested in tvupload.test.js). Only TvAppSettings.svelte
// (lazy chunk) imports this. Client-side help only: the server keeps its strict checks (tvapp.py _upload).
// - normalise what people type (spaces, a leading v: "v1.2" -> "1.2")
// - prefill the version name from the APK file name (zapp-tv-<ver>.apk, v prefix ok)
// - read the release's zapp-tv-<ver>.json ({versionName, versionCode}) to fill both boxes
// - per-field errors and a "looks swapped" hint
import { okVersion, okCode } from './tvapp.js';

export const MAX_META = 2048; // zapp-tv-<ver>.json is ~50 bytes; anything over 2 KB is not ours

/** trim, drop a leading v / V (and spaces after it): " v1.2 " -> "1.2"; codes only trim */
export const normVer = (v) => String(v ?? '').trim().replace(/^[vV]\s*/, '');
export const normCode = (v) => String(v ?? '').trim();

// zapp-tv-1.2.apk, zapp-tv-v1.1.2.apk, Zapp-TV-1.2 (1).apk (browser duplicate download), .json too
const NAME_RE = /^zapp-tv-v?(\d{1,4}(?:\.\d{1,4}){1,3})(?: ?\(\d{1,3}\))?\.(?:apk|json)$/i;

/** version from a release file name, '' when it does not match */
export function verFromName(name) {
  const m = NAME_RE.exec(String(name ?? '').trim());
  return m && okVersion(m[1]) ? m[1] : '';
}

/** files from one picker -> {apk, meta}: first .apk and first .json (either may be null) */
export function splitPick(files) {
  let apk = null, meta = null;
  for (const f of files ? Array.from(files) : []) {
    const n = String(f?.name || '');
    if (!apk && /\.apk$/i.test(n)) apk = f;
    else if (!meta && /\.json$/i.test(n)) meta = f;
  }
  return { apk, meta };
}

/** text of a version file -> {ok: true, name, code} | {ok: false, key} (key = i18n key under tvapp.) */
export function parseMeta(text) {
  let j;
  try {
    j = JSON.parse(String(text ?? ''));
  } catch {
    return { ok: false, key: 'tvapp.errJson' };
  }
  if (!j || typeof j !== 'object' || Array.isArray(j)) return { ok: false, key: 'tvapp.errJson' };
  const vn = j.versionName, vc = j.versionCode;
  const name = typeof vn === 'string' ? normVer(vn) : '';
  const code = typeof vc === 'number' || typeof vc === 'string' ? okCode(vc) : null;
  if (!okVersion(name) || code == null) return { ok: false, key: 'tvapp.errJsonFields' };
  return { ok: true, name, code };
}

/** read a picked version file: size check first (never reads big files), then parseMeta; read errors -> errJsonRead */
export async function readMeta(file) {
  if (!file) return { ok: false, key: 'tvapp.errJsonRead' };
  if (!(file.size > 0) || file.size > MAX_META) return { ok: false, key: 'tvapp.errJsonBig' };
  let text;
  try {
    text = await file.text();
  } catch {
    return { ok: false, key: 'tvapp.errJsonRead' };
  }
  return parseMeta(text);
}

/** per-field check of the (already normalised) boxes -> {ver, code}: i18n key or '' per field */
export const fieldErrs = (ver, code) => ({
  ver: okVersion(ver) ? '' : 'tvapp.errVer',
  code: okCode(code) == null ? 'tvapp.errCode' : '',
});

/** the two boxes look swapped: a plain number in the name box and a dotted version in the code box */
export const swapped = (ver, code) => /^\d{1,10}$/.test(normVer(ver)) && okVersion(normVer(code));

/** shorten a file name for messages */
export const short = (n) => {
  const s = String(n ?? '');
  return s.length > 60 ? `${s.slice(0, 57)}...` : s;
};
