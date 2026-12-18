// Which English strings ship in the main bundle (pure, no Vite: used by vite.config.js and i18n.test.js).
// en.json stays ONE file. At build time it is split: SHELL (whole sections or single key paths) goes into
// the main bundle, the rest of every other top-level section becomes its own lazy chunk. Keep SHELL to what
// the first paint (App shell, rail, profile switch) needs; the sign-in page loads "login" with its chunk; i18n.test.js checks that every literal
// key used by a statically imported module is in it.
export const SHELL = [
  '_meta',
  'app',
  'common',
  'layout',
  'pip',
  'recent',
  'spotlight',
  'sync',
  'catalog.live',
  'login.signOut',
  'profiles.manage',
  'profiles.switchTitle',
  'badge', // dev93: Subs / New tile badges (Shelf, grids, title page; 4 short strings)
  'tools.aspect', // dev93: picture shape key (A) label on the live / VOD player
  'tools.mode',
  // Phase 2: 'guide' and 'player' are lazy (they come with the Guide / Player chunks); only the keys the main
  // bundle itself turns into stored text stay here (player error lines, channel load error, report action)
  'player.err',
  'player.failed',
  'guide.loadChannels',
  'guide.report',
  'dvr.toast', // dev97: DVR action toasts (App.svelte, after a Record / Stop / Cancel from the guide or player)
];

const get = (o, path) => path.reduce((v, k) => (v && typeof v === 'object' ? v[k] : undefined), o);

/** en -> { main, parts }. main: shell sections (key paths kept as dotted keys, flat() reads both);
 *  parts: section -> what is left of it. main + parts together hold every string exactly once. */
export function splitEn(en, shell = SHELL) {
  const main = {};
  const parts = {};
  for (const sec in en) {
    const v = en[sec];
    if (shell.includes(sec) || !v || typeof v !== 'object') {
      main[sec] = v; // whole section (or a top-level leaf) in the shell
      continue;
    }
    const rest = structuredClone(v);
    for (const p of shell) {
      if (!p.startsWith(sec + '.')) continue;
      const path = p.split('.').slice(1);
      const val = get(v, path);
      if (val === undefined) continue;
      main[p] = val;
      const parent = get(rest, path.slice(0, -1));
      if (parent) delete parent[path.at(-1)];
    }
    parts[sec] = rest;
  }
  return { main, parts };
}

/** True when a dot key is covered by the shell. */
export const inShell = (key, shell = SHELL) => shell.some((s) => key === s || key.startsWith(s + '.'));
