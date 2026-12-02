// Profiles (who is watching). The server scopes favourites, watch later, liked, resume points, play log and
// dashboard layouts per profile; this browser's choice is the cookie zapp_p (sent with every request, media
// URLs included) plus localStorage zapp.profile. A switch sets both and reloads, so no client cache can carry
// one profile's rows into another. One tiny GET /api/profiles per page load (index.html starts it with the
// JS download). With a single profile nothing is stored and no picker or switcher shows.

const LS = 'zapp.profile';
const COOKIE = 'zapp_p';

const lsGet = () => {
  try {
    return Number(localStorage.getItem(LS)) || 0;
  } catch {
    return 0;
  }
};

// Profile id this page runs as (sync, from the stored choice): used for per-profile localStorage keys.
export const pid = lsGet() || 1;
/** '' for the Default profile (original keys), '.p<id>' for the others. */
export const sfx = pid === 1 ? '' : `.p${pid}`;

class Profiles {
  list = $state.raw([]);
  active = $state(pid);
  max = $state(10);
  device = $state(false);
  loaded = $state(false);
  prefs = $state.raw(null); // dev93: the active profile's player prefs from the server ({night}), null = unknown
  scope = $state(''); // Dashboard activity filter: '' = this profile, 'all', or another profile id
  // kids.py: kids = kid profiles { "<id>": { groups: [live group ids], vod } }, pin = a household PIN is set,
  // slock = Settings lock on, lock = this browser / TV runs a kid profile (leaving needs the PIN, if one is set)
  k = $state.raw({ kids: {}, pin: false, slock: false, lock: null });
  trakt = $state(0); // dev116: 0 no Trakt app key, 1 app set (this profile unlinked), 2 linked
}
export const P = new Profiles();

/** Query suffix for /api/stats and /api/playback ('' for the active profile). */
export const scopeQ = (sep = '?') => (P.scope ? `${sep}profile=${P.scope}` : '');

/** Kid config of a profile (default: the active one), or null. */
export const kidOf = (id = P.active) => P.k.kids[id] || null;
/** Leaving the active profile needs the PIN (kid profile and a PIN is set; no PIN: leaving is free). */
export const needsPin = () => !!(kidOf() && P.k.pin);

export const current = () => P.list.find((p) => p.id === P.active) || null;
export const initial = (p) => ([...(p?.name || '?').trim()][0] || '?').toUpperCase();

function setCookie(id) {
  document.cookie = id
    ? `${COOKIE}=${id}; path=/; max-age=34560000; SameSite=Lax`
    : `${COOKIE}=; path=/; max-age=0; SameSite=Lax`;
}

function remember(id) {
  try {
    if (id) localStorage.setItem(LS, String(id));
    else localStorage.removeItem(LS);
  } catch {}
  setCookie(id);
}

/** After a login: the profile named like the Dispatcharr user (id from the server) becomes this browser's
 *  choice. No match (null): nothing changes, the picker works as before. */
export function prefer(id) {
  if (Number.isInteger(id) && id > 0) remember(id);
}

/** Sign out: drop this browser's profile choice. */
export const forget = () => remember(0);

/** Switch profile: store the choice, reload (fresh preloads and stores under the new profile). Leaving a kid
 *  profile (pin given) and every TV switch go through the server first (kids.py); -> the answer when refused. */
export async function switchTo(id, pin) {
  if (P.device || kidOf() || pin != null) {
    const { pinPost } = await import('./pin-core.js');
    const a = await pinPost('/api/profiles/switch', pin != null ? { id, pin } : { id });
    if (!a.ok) return a;
  }
  if (!P.device) remember(id);
  location.reload();
  return { ok: true };
}

export function apply(d) {
  if (!d || !Array.isArray(d.profiles)) return;
  P.list = d.profiles;
  P.active = d.active || 1;
  P.max = d.max || 10;
  P.device = !!d.device;
  P.prefs = d.prefs && typeof d.prefs === 'object' ? d.prefs : null;
  P.k = { kids: d.kids || {}, pin: !!d.pin, slock: !!d.slock, lock: d.lock || null };
  P.trakt = d.trakt | 0;
  P.loaded = true;
}

let pending = null;
/** GET /api/profiles once (the index.html request when it is there). */
export function load() {
  if (!pending) {
    const pre = window.__zappProf;
    window.__zappProf = null;
    pending = (pre || fetch('/api/profiles', { cache: 'no-store' }).then((r) => (r.ok ? r.json() : null)))
      .catch(() => null)
      .then((d) => (apply(d), d));
  }
  return pending;
}

/** Fresh list after a change in Settings > Profiles. */
export async function reload() {
  const r = await fetch('/api/profiles', { cache: 'no-store' });
  if (r.ok) apply(await r.json());
}

/** Boot decision (main.js): 'app' | 'picker' | 'reload' (the stored choice lost its cookie: set it again). */
export async function boot() {
  const want = lsGet();
  const d = await load();
  if (!d) return 'app'; // old server / offline: profile 1, as before
  const ids = d.profiles.map((p) => p.id);
  if (d.device) return 'app';
  if (d.lock) {
    // this session is held on a kid profile by the server: follow it (leaving needs the PIN)
    if (want === d.lock) return 'app';
    remember(d.lock);
    return 'reload';
  }
  if (want && !ids.includes(want)) {
    remember(0); // that profile was deleted
    if (d.profiles.length > 1) return 'picker';
    return d.chosen ? 'reload' : 'app';
  }
  if (d.profiles.length <= 1) {
    if (want || d.chosen) remember(0); // single profile: nothing stored
    return want && want !== 1 ? 'reload' : 'app';
  }
  if (!want) return 'picker';
  if (!d.chosen || d.active !== want) {
    // cookie gone (cleared, expired) but the choice is here: set it again, once per tab
    try {
      if (sessionStorage.getItem('zapp.profFix')) return 'app';
      sessionStorage.setItem('zapp.profFix', '1');
    } catch {}
    setCookie(want);
    return 'reload';
  }
  return 'app';
}
